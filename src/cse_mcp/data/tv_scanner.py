"""Layer 2: TradingView Scanner — DIRECT integration (no tradingview_ta).

Replaces the old ``tradingview_ta`` library with a single direct POST to
TradingView's public scanner endpoint:

    POST https://scanner.tradingview.com/srilanka/scan
    {"symbols": {"tickers": ["CSELK:LOLC.N0000", ...], "query": {"types": []}},
     "columns": [...], "sort": {...}, "range": [0, N]}

Response shape:
    {"totalCount": n,
     "data": [{"s": "CSELK:LOLC.N0000", "d": [<column values in order>]}, ...]}

Why direct?
* No dependency on an unmaintained wrapper library (tradingview_ta's last
  PyPI releases are years old and it blocks with 3s/6s/12s/24s sleeps).
* One POST can screen every symbol you pass (bulk), instead of N calls.
* Full column control: we ask only for fields the MCP tools expose.
* We add our own pacing (>= MIN_GAP_SEC between calls globally) and
  polite exponential backoff honouring Retry-After on 429/403.

Interval handling: TradingView scanner columns accept a timeframe
suffix, e.g. ``RSI|1W`` for weekly, ``RSI|60`` for 1-hour. The daily
columns have no suffix. If the scanner returns no usable values for a
non-daily interval, the hybrid layer in tv_api.py falls back to local
calculation from CSE candles.

This endpoint is unofficial/undocumented (same one tradingview_ta used).
No API key is required today, but TradingView may change or throttle it
at any time — which is exactly why Layer 3 (local calculation) exists.
"""

import os
import threading
import time

import requests

from cse_mcp.data.cache import TTLCache

SCANNER_URL = "https://scanner.tradingview.com/srilanka/scan"
EXCHANGE = "CSELK"
SCREENER = "srilanka"

TIMEOUT = 20
MAX_RETRIES = 3
CACHE_TTL_SEC = 60  # scanner snapshots: 1 minute is plenty for MCP use
# Minimum seconds between scanner calls made by this process (globally,
# across all symbols/tools). Keeps us polite and avoids 429 bursts.
MIN_GAP_SEC = float(os.environ.get("TV_MIN_GAP_SEC", "1.0"))

_cache = TTLCache(default_ttl=CACHE_TTL_SEC)
_pace_lock = threading.Lock()
_last_call_at = 0.0

# interval (MCP-facing) -> scanner column suffix
INTERVAL_SUFFIX = {
    "1m": "|1",
    "5m": "|5",
    "15m": "|15",
    "30m": "|30",
    "1h": "|60",
    "2h": "|120",
    "4h": "|240",
    "1d": "",
    "1w": "|1W",
    "1M": "|1M",
}
VALID_INTERVALS = list(INTERVAL_SUFFIX.keys())

# (scanner column name without suffix, internal key)
BASE_COLUMNS = [
    ("close", "close"),
    ("open", "open"),
    ("high", "high"),
    ("low", "low"),
    ("volume", "volume"),
    ("RSI", "rsi"),
    ("MACD.macd", "macd"),
    ("MACD.signal", "macd_signal"),
    ("Stoch.K", "stoch_k"),
    ("Stoch.D", "stoch_d"),
    ("CCI20", "cci_20"),
    ("ADX", "adx"),
    ("Mom", "mom"),
    ("AO", "ao"),
    ("EMA10", "ema_10"),
    ("EMA20", "ema_20"),
    ("EMA50", "ema_50"),
    ("EMA200", "ema_200"),
    ("SMA10", "sma_10"),
    ("SMA20", "sma_20"),
    ("SMA50", "sma_50"),
    ("SMA200", "sma_200"),
    ("VWMA", "vwma"),
    ("HullMA9", "hull"),
    ("BB.upper", "bb_upper"),
    ("BB.middle", "bb_middle"),
    ("BB.lower", "bb_lower"),
    ("Recommend.All", "recommend_all"),
    ("Recommend.Other", "recommend_other"),
    ("Recommend.MA", "recommend_ma"),
]


def suffix_for_interval(interval):
    return INTERVAL_SUFFIX.get(interval)


def build_columns(interval):
    suffix = suffix_for_interval(interval) or ""
    return [f"{name}{suffix}" for name, _key in BASE_COLUMNS]


def build_payload(symbols, interval="1d"):
    tickers = [f"{EXCHANGE}:{s.strip().upper()}" for s in symbols]
    return {
        "symbols": {"tickers": tickers, "query": {"types": []}},
        "columns": build_columns(interval),
        "sort": {"sortBy": "name", "sortOrder": "asc"},
        "range": [0, len(tickers)],
    }


def clear_cache():
    _cache.clear()


def _pace():
    """Enforce MIN_GAP_SEC between scanner calls (thread-safe)."""
    global _last_call_at
    if MIN_GAP_SEC <= 0:
        with _pace_lock:
            _last_call_at = time.time()
        return
    with _pace_lock:
        wait = MIN_GAP_SEC - (time.time() - _last_call_at)
        if wait > 0:
            time.sleep(wait)
        _last_call_at = time.time()


def _parse_retry_after(response):
    try:
        return min(float(response.headers.get("Retry-After", "")), 60.0)
    except (TypeError, ValueError, AttributeError):
        return None


def _post_scan(payload):
    """POST to the scanner with pacing + exponential backoff.

    Returns (json_dict, None) or (None, error_message).
    """
    last_error = None
    delay = 2.0
    for attempt in range(1, MAX_RETRIES + 1):
        _pace()
        try:
            response = requests.post(
                SCANNER_URL,
                json=payload,
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": "Mozilla/5.0 (compatible; cse-market-mcp/1.0)",
                },
                timeout=TIMEOUT,
            )
        except requests.exceptions.Timeout:
            return None, f"TradingView scanner timed out after {TIMEOUT}s"
        except requests.exceptions.ConnectionError:
            return None, "Cannot connect to scanner.tradingview.com"
        except Exception as e:  # pragma: no cover - defensive
            return None, str(e)

        if response.status_code == 200:
            try:
                return response.json(), None
            except ValueError:
                last_error = "TradingView scanner returned a non-JSON (empty?) response"
        elif response.status_code in (429, 403):
            last_error = f"TradingView scanner rate-limited us (HTTP {response.status_code})"
            retry_after = _parse_retry_after(response)
            if retry_after is not None:
                delay = retry_after
        else:
            return None, f"TradingView scanner HTTP {response.status_code}: {response.text[:200]}"

        if attempt < MAX_RETRIES:
            time.sleep(delay)
            delay *= 2
            if delay > 30:
                delay = 30

    return None, (
        f"{last_error} after {MAX_RETRIES} attempts. "
        "Wait a minute and try again, or the MCP will fall back to local calculation."
    )


def _recommendation_from_score(score):
    """Map Recommend.All (-1..1) to TradingView-style label + rough counts."""
    if not isinstance(score, (int, float)):
        return None
    if score >= 0.5:
        rec = "STRONG_BUY"
    elif score >= 0.1:
        rec = "BUY"
    elif score <= -0.5:
        rec = "STRONG_SELL"
    elif score <= -0.1:
        rec = "SELL"
    else:
        rec = "NEUTRAL"
    # Approximate vote counts on TradingView's ~15-oscillator / ~15-MA
    # scale so existing clients that read buy/neutral/sell keep working.
    magnitude = abs(score)
    total = 30
    directional = round(magnitude * total)
    buy = directional if score > 0 else 0
    sell = directional if score < 0 else 0
    return {"recommendation": rec, "buy": buy, "neutral": total - directional, "sell": sell}


def _row_to_public(symbol, values, interval):
    """Map one scanner row (values aligned with BASE_COLUMNS) to the
    public shape used by the MCP tools (same shape as the old tv_api)."""
    row = {}
    for (_col, key), value in zip(BASE_COLUMNS, values):
        row[key] = value

    if row.get("close") is None and row.get("rsi") is None:
        return {"error": "No data returned by TradingView scanner for this symbol"}

    score_summary = _recommendation_from_score(row.get("recommend_all"))
    summary = score_summary or {
        "recommendation": "NEUTRAL", "buy": 0, "neutral": 0, "sell": 0,
    }
    bb_upper, bb_lower = row.get("bb_upper"), row.get("bb_lower")
    return {
        "symbol": symbol,
        "interval": interval,
        "source": "tradingview_scanner",
        "recommend_all_raw": row.get("recommend_all"),
        "summary": summary,
        "price": {
            "close": row.get("close"),
            "open": row.get("open"),
            "high": row.get("high"),
            "low": row.get("low"),
            "volume": row.get("volume"),
        },
        "oscillators": {
            "rsi": row.get("rsi"),
            "rsi_prev": None,  # scanner scan does not expose RSI[1] reliably
            "macd": row.get("macd"),
            "macd_signal": row.get("macd_signal"),
            "macd_hist": (
                round(row["macd"] - row["macd_signal"], 6)
                if isinstance(row.get("macd"), (int, float))
                and isinstance(row.get("macd_signal"), (int, float))
                else None
            ),
            "stoch_k": row.get("stoch_k"),
            "stoch_d": row.get("stoch_d"),
            "cci_20": row.get("cci_20"),
            "adx": row.get("adx"),
            "mom": row.get("mom"),
            "ao": row.get("ao"),
            "summary": {
                "recommendation": (_recommendation_from_score(row.get("recommend_other")) or summary)["recommendation"],
                "buy": (_recommendation_from_score(row.get("recommend_other")) or summary)["buy"],
                "neutral": (_recommendation_from_score(row.get("recommend_other")) or summary)["neutral"],
                "sell": (_recommendation_from_score(row.get("recommend_other")) or summary)["sell"],
            },
        },
        "moving_averages": {
            "ema_10": row.get("ema_10"),
            "ema_20": row.get("ema_20"),
            "ema_50": row.get("ema_50"),
            "ema_200": row.get("ema_200"),
            "sma_10": row.get("sma_10"),
            "sma_20": row.get("sma_20"),
            "sma_50": row.get("sma_50"),
            "sma_200": row.get("sma_200"),
            "vwma": row.get("vwma"),
            "hull": row.get("hull"),
            "summary": {
                "recommendation": (_recommendation_from_score(row.get("recommend_ma")) or summary)["recommendation"],
                "buy": (_recommendation_from_score(row.get("recommend_ma")) or summary)["buy"],
                "neutral": (_recommendation_from_score(row.get("recommend_ma")) or summary)["neutral"],
                "sell": (_recommendation_from_score(row.get("recommend_ma")) or summary)["sell"],
            },
        },
        "bollinger_bands": {
            "upper": bb_upper,
            "middle": row.get("bb_middle"),
            "lower": bb_lower,
            "width": (
                round(bb_upper - bb_lower, 4)
                if isinstance(bb_upper, (int, float)) and isinstance(bb_lower, (int, float))
                else None
            ),
        },
    }


def parse_scan_response(payload, requested_symbols, interval="1d"):
    """Parse a scanner JSON payload into {SYMBOL: public_dict}."""
    results = {}
    rows = (payload or {}).get("data") or []
    by_symbol = {}
    for entry in rows:
        if not isinstance(entry, dict):
            continue
        raw_symbol = entry.get("s", "")
        symbol = raw_symbol.split(":", 1)[-1].strip().upper()
        by_symbol[symbol] = entry.get("d") or []
    for symbol in requested_symbols:
        sym = symbol.strip().upper()
        values = by_symbol.get(sym)
        if values is None:
            results[sym] = {"error": "No data returned by TradingView scanner for this symbol"}
        else:
            results[sym] = _row_to_public(sym, values, interval)
    return results


def scan_indicators(symbols, interval="1d"):
    """Scan one or more CSE symbols in ONE POST. Returns (dict, error).

    Dict keys are upper-case symbols; values are the public indicator
    dict (or {"error": ...} per-symbol). Top-level error is only set
    when the request itself fails (network / rate-limit / bad HTTP),
    so callers can fall back to Layer 3.
    """
    symbols = [s.strip().upper() for s in symbols if s and s.strip()]
    if not symbols:
        return None, "symbols list is required"
    if suffix_for_interval(interval) is None:
        return None, (
            f"Invalid interval '{interval}'. Valid: {VALID_INTERVALS}"
        )

    cache_key = (tuple(symbols), interval)
    cached = _cache.get(cache_key)
    if cached is not None:
        return cached, None

    payload = build_payload(symbols, interval)
    data, error = _post_scan(payload)
    if error:
        return None, error

    results = parse_scan_response(data, symbols, interval)
    # Only cache when at least one symbol returned usable data.
    if any("error" not in v for v in results.values()):
        _cache.set(cache_key, results)
    return results, None


def scan_one(symbol, interval="1d"):
    """Convenience wrapper: scan a single symbol -> (public_dict, error)."""
    results, error = scan_indicators([symbol], interval)
    if error:
        return None, error
    item = results.get(symbol.strip().upper(), {})
    if "error" in item:
        return None, item["error"]
    return item, None
