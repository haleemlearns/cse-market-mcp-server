"""Layer 1: CSE (cse.lk) API — direct integration.

Unofficial endpoints used by the cse.lk web portal (documented at
https://github.com/GH0STH4CKER/Colombo-Stock-Exchange-CSE-API-Documentation).
All calls are HTTP POST with form data to https://www.cse.lk/api/<endpoint>.
Note CSE's own spelling: "Summery", not "Summary" — must match exactly.

This module is the *price/chart truth* for the server:
  * Layer 2 (TradingView scanner) provides indicator signals.
  * Layer 3 (local indicators) computes RSI/MACD/etc. from the OHLCV
    candles returned here when Layer 2 is unavailable.

Verified-by // needs-live-check: endpoints were documented by the
community repo above and by the shapes already used in the original
codebase. This sandbox cannot reach cse.lk, so run one live smoke pass
(see README "Live verification checklist") before relying on new
fields such as marketStatus.
"""

import copy
from datetime import datetime, timedelta, timezone

# Sri Lanka has no DST (UTC+05:30) — fixed offset avoids tzdata deps
# (Windows/Python installations don't always bundle the IANA database).
SRI_LANKA_TZ = timezone(timedelta(hours=5, minutes=30), name="Asia/Colombo")

import requests

from cse_mcp.data.cache import TTLCache

BASE_URL = "https://www.cse.lk/api/"
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}
TIMEOUT = 15

# Numeric `period` values understood by companyChartDataByStock.
# 1/3/6/12 behave like months of history; 0 returns the latest chart.
# BUG FIX vs original code: 1W was also mapped to 0 (identical to 1D).
# 1W now fetches 1M of daily candles and get_chart_data() aggregates
# them into weekly candles locally.
PERIOD_MAP = {
    "1D": 0,
    "1W": 1,
    "1M": 1,
    "3M": 3,
    "6M": 6,
    "1Y": 12,
}

# Caches ---------------------------------------------------------------
_company_cache = TTLCache(default_ttl=15)      # prices move: 15s only
_stock_id_cache = TTLCache(default_ttl=3600)   # symbol -> stockId is stable
_trades_cache = TTLCache(default_ttl=30)       # shared by top gainers/losers/volume
_chart_cache = TTLCache(default_ttl=60)        # candles don't change intraday much
_summary_cache = TTLCache(default_ttl=30)
_sectors_cache = TTLCache(default_ttl=30)
_price_list_cache = TTLCache(default_ttl=15)       # todaySharePrice / tradeSummary
_announcements_cache = TTLCache(default_ttl=300)   # announcement lists change slowly


def clear_caches():
    for cache in (
        _company_cache,
        _stock_id_cache,
        _trades_cache,
        _chart_cache,
        _summary_cache,
        _sectors_cache,
        _price_list_cache,
        _announcements_cache,
    ):
        cache.clear()


def _post(endpoint: str, payload: dict = None) -> tuple:
    """POST form data to a cse.lk endpoint. Returns (json, None) | (None, error)."""
    try:
        response = requests.post(
            BASE_URL + endpoint,
            data=payload or {},
            headers=HEADERS,
            timeout=TIMEOUT,
        )
    except requests.exceptions.Timeout:
        return None, f"Request timed out after {TIMEOUT}s"
    except requests.exceptions.ConnectionError:
        return None, "Cannot connect to cse.lk"
    except Exception as e:
        return None, str(e)

    try:
        response.raise_for_status()
    except requests.exceptions.HTTPError as e:
        return None, f"HTTP {response.status_code}: {str(e)}"
    try:
        return response.json(), None
    except ValueError:
        return None, f"cse.lk returned a non-JSON response (HTTP {response.status_code})"


# ----------------------------------------------------------------------
# Company / price
# ----------------------------------------------------------------------
def get_company_info(symbol: str) -> tuple:
    symbol = symbol.strip().upper()
    cached = _company_cache.get(symbol)
    if cached is not None:
        return copy.deepcopy(cached), None
    data, error = _post("companyInfoSummery", {"symbol": symbol})
    if error:
        return None, error
    try:
        info = data.get("reqSymbolInfo", {}) if isinstance(data, dict) else {}
        beta = data.get("reqSymbolBetaInfo", {}) if isinstance(data, dict) else {}
        logo = data.get("reqLogo", {}) if isinstance(data, dict) else {}
        result = {
            "symbol": info.get("symbol") or symbol,
            "name": info.get("name"),
            "last_traded_price": info.get("lastTradedPrice"),
            "change": info.get("change"),
            "change_pct": info.get("changePercentage"),
            "market_cap": info.get("marketCap"),
            "stock_id": logo.get("id"),
            "beta_spsl": beta.get("betaValueSPSL"),
            "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": "cse_lk_direct",
        }
        _company_cache.set(symbol, copy.deepcopy(result))
        if result.get("stock_id") is not None:
            _stock_id_cache.set(symbol, result["stock_id"])
        return result, None
    except Exception as e:
        return None, f"Parse error: {e}"


def _get_stock_id(symbol: str) -> tuple:
    symbol = symbol.strip().upper()
    cached = _stock_id_cache.get(symbol)
    if cached is not None:
        return cached, None
    company, error = get_company_info(symbol)
    if error:
        return None, error
    stock_id = company.get("stock_id")
    if not stock_id:
        return None, f"No stockId found for {symbol}"
    return stock_id, None


def _epoch_ms_to_sri_lanka(value):
    """Convert CSE epoch-ms timestamps to an ISO string in Asia/Colombo."""
    if not isinstance(value, (int, float)):
        return None
    try:
        dt = datetime.fromtimestamp(value / 1000.0, tz=timezone.utc)
        return dt.astimezone(SRI_LANKA_TZ).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


# ----------------------------------------------------------------------
# Market summary / sectors / status
# ----------------------------------------------------------------------
def get_market_summary() -> tuple:
    """dailyMarketSummery returns a list whose items may be dicts or
    single-element lists wrapping a dict — handle both (as before)."""
    cached = _summary_cache.get("daily")
    if cached is not None:
        return copy.deepcopy(cached), None
    data, error = _post("dailyMarketSummery")
    if error:
        return None, error
    try:
        raw_list = data if isinstance(data, list) else []
        if not raw_list:
            return None, f"Empty response from dailyMarketSummery (type: {type(data).__name__})"
        results = []
        for item in raw_list:
            if isinstance(item, list):
                if not item:
                    continue
                item = item[0]
            if not isinstance(item, dict):
                continue
            results.append(
                {
                    "summary_type": "daily_completed_session",
                    "freshness_note": (
                        "This is CSE dailyMarketSummery (completed-session "
                        "report). Until CSE publishes today's end-of-day "
                        "summary it returns the PREVIOUS trading day — "
                        "check trade_date_sri_lanka before quoting it as "
                        "today. For current intraday ASPI/S&P SL20 use "
                        "get_live_market_summary."
                    ),
                    "trade_date": item.get("tradeDate"),
                    "trade_date_sri_lanka": _epoch_ms_to_sri_lanka(item.get("tradeDate")),
                    "asi": item.get("asi"),
                    "sp_sl20": item.get("spp"),
                    "triasi": item.get("triasi"),
                    "market_turnover": item.get("marketTurnover"),
                    "equity_turnover": item.get("equityTurnover"),
                    "market_trades": item.get("tradesNo"),
                    "domestic_trades": item.get("tradesNoDomestic"),
                    "foreign_trades": item.get("tradesNoForeign"),
                    "volume": item.get("volumeOfTurnOverNumber"),
                    "market_cap": item.get("marketCap"),
                    "listed_companies": item.get("listedCompanyNumber"),
                    "traded_companies": item.get("tradeCompanyNumber"),
                    "per": item.get("per"),
                    "pbv": item.get("pbv"),
                    "dividend_yield": item.get("dy"),
                    "domestic_purchase": item.get("equityDomesticPurchase"),
                    "domestic_sales": item.get("equityDomesticSales"),
                    "foreign_purchase": item.get("equityForeignPurchase"),
                    "foreign_sales": item.get("equityForeignSales"),
                }
            )
        _summary_cache.set("daily", copy.deepcopy(results))
        return results, None
    except Exception as e:
        return None, f"Parse error: {e} — raw: {str(data)[:300]}"


def _parse_index_snapshot(data, index_key, index_name):
    """Parse one live index payload.

    Live shape (verified 28 Dec 2026 against cse.lk):
      aspiData -> {"value": 20678.81, "lowValue": ..., "highValue": ...,
                   "change": -112.14, "percentage": -0.539...,
                   "sectorId": 1.0, "timestamp": <epoch ms>}
      snpData  -> same shape, sectorId 40.0
    """
    if not isinstance(data, dict) or data.get("value") is None:
        return {index_key: None, "error": f"Unexpected {index_key} response: {str(data)[:200]}"}
    ts = data.get("timestamp")
    return {
        index_key: {
            "name": index_name,
            "value": data.get("value"),
            "low": data.get("lowValue"),
            "high": data.get("highValue"),
            "change": data.get("change"),
            "change_pct": data.get("percentage"),
            "as_of_epoch_ms": ts,
            "as_of_sri_lanka": _epoch_ms_to_sri_lanka(ts),
        }
    }


def get_live_market_summary() -> tuple:
    """Current-session market snapshot from CSE's live endpoints.

    Combines aspiData + snpData + marketSummery (all verified live
    28 Dec 2026: ASPI 20678.81 / turnover LKR 2.058B / 15,771 trades
    matched the intraday feed, whereas dailyMarketSummery still
    returned the previous trading day, 24 Dec).

    NOTE: each endpoint carries its OWN timestamp and they can differ
    by minutes (e.g. snpData lagging aspiData) — always quote the
    per-index as_of_sri_lanka, not just the values. After market
    close these endpoints keep showing the just-closed session.
    """
    cached = _summary_cache.get("live")
    if cached is not None:
        return copy.deepcopy(cached), None

    result = {
        "source": "cse_lk_live_endpoints",
        "fetched_at_sri_lanka": datetime.now(SRI_LANKA_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "note": (
            "Live/current-session snapshot (aspiData + snpData + "
            "marketSummery). Each index has its own as_of_sri_lanka "
            "timestamp — endpoints may lag each other by minutes."
        ),
    }
    errors = {}

    aspi_data, error = _post("aspiData")
    if error:
        errors["aspi"] = error
    else:
        result.update(_parse_index_snapshot(aspi_data, "aspi", "ASPI (All Share Price Index)"))

    snp_data, error = _post("snpData")
    if error:
        errors["sp_sl20"] = error
    else:
        parsed = _parse_index_snapshot(snp_data, "sp_sl20", "S&P SL20")
        result.update(parsed)

    mkt_data, error = _post("marketSummery")
    if error:
        errors["market"] = error
    elif isinstance(mkt_data, dict):
        ts = mkt_data.get("tradeDate")
        result["market"] = {
            "turnover_lkr": mkt_data.get("tradeVolume"),
            "share_volume": mkt_data.get("shareVolume"),
            "trades": mkt_data.get("trades"),
            "as_of_epoch_ms": ts,
            "as_of_sri_lanka": _epoch_ms_to_sri_lanka(ts),
        }
    else:
        errors["market"] = f"Unexpected marketSummery response: {str(mkt_data)[:200]}"

    if errors:
        result["errors"] = errors
    if not any(result.get(k) for k in ("aspi", "sp_sl20", "market")):
        return None, f"All live CSE index endpoints failed: {errors}"

    _summary_cache.set("live", copy.deepcopy(result), ttl=15)
    return result, None


def get_all_sectors() -> tuple:
    cached = _sectors_cache.get("sectors")
    if cached is not None:
        return copy.deepcopy(cached), None
    data, error = _post("allSectors")
    if error:
        return None, error
    try:
        sectors_raw = data if isinstance(data, list) else []
        results = []
        for s in sectors_raw:
            if not isinstance(s, dict):
                continue
            results.append(
                {
                    "sector_id": s.get("sectorId"),
                    "symbol": s.get("symbol"),
                    "name": s.get("name"),
                    "index_name": s.get("indexName"),
                    "index_value": s.get("indexValue"),
                    "change": s.get("change"),
                    "change_pct": s.get("percentage"),
                    "trades_today": s.get("sectorTradeToday"),
                    "volume_today": s.get("sectorVolumeToday"),
                    "turnover_today": s.get("sectorTurnoverToday"),
                    "previous_close": s.get("sectorPreviousClose"),
                }
            )
        _sectors_cache.set("sectors", copy.deepcopy(results))
        return results, None
    except Exception as e:
        return None, f"Parse error: {e}"


def get_market_status() -> tuple:
    """marketStatus endpoint -> {"status": "Market Open" | "Market Closed", ...}."""
    data, error = _post("marketStatus")
    if error:
        return None, error
    if isinstance(data, dict) and data.get("status"):
        return {
            "status": data.get("status"),
            "is_open": str(data.get("status")).strip().lower().find("open") >= 0
            and str(data.get("status")).strip().lower().find("closed") < 0,
            "raw": data,
            "source": "cse_lk_direct",
        }, None
    return {"status": None, "raw": data, "source": "cse_lk_direct"}, None


# ----------------------------------------------------------------------
# Chart data (OHLCV candles) — Layer 1 input for Layer 3
# ----------------------------------------------------------------------
def _format_timestamp(value):
    """CSE compact candles use epoch-milliseconds in field `t`.
    Convert those to ISO strings; leave anything else untouched."""
    if isinstance(value, (int, float)) and value > 1e11:  # ms since epoch
        try:
            return datetime.fromtimestamp(value / 1000.0, tz=timezone.utc).isoformat()
        except (OverflowError, OSError, ValueError):
            return value
    return value


def _find_candle_list(data, depth=0):
    """Recursively locate the candle list inside a CSE chart response.

    Observed shapes:
      * [ ...candles... ]
      * {"chartData": [...]}                        (community docs)
      * {"reqTradeSummery": {"chartData": [...]}}   (community docs)
      * {"reqTradeSummery": [...]}                    (older code path)
      * {"<any key>": [...]}
    """
    if depth > 4:
        return None
    if isinstance(data, list):
        if data and isinstance(data[0], (dict, list)):
            return data
        return data if not data else None
    if isinstance(data, dict):
        for preferred in ("chartData", "candles", "data", "reqTradeSummery"):
            if preferred in data:
                found = _find_candle_list(data[preferred], depth + 1)
                if found is not None:
                    return found
        for val in data.values():
            if isinstance(val, (dict, list)):
                found = _find_candle_list(val, depth + 1)
                if found is not None:
                    return found
    return None


def _parse_one_candle(c):
    if isinstance(c, list):
        # Legacy assumed shape: [timestamp, open, high, low, close, volume]
        return {
            "timestamp": _format_timestamp(c[0]) if len(c) > 0 else None,
            "open": c[1] if len(c) > 1 else None,
            "high": c[2] if len(c) > 2 else None,
            "low": c[3] if len(c) > 3 else None,
            "close": c[4] if len(c) > 4 else None,
            "volume": c[5] if len(c) > 5 else None,
        }
    if isinstance(c, dict):
        # Compact CSE shape (documented):
        #   {"h": high, "l": low, "o": open, "p": price/close,
        #    "c": change, "pc": change%, "q": qty/volume, "t": epoch ms}
        # NOTE: in this shape `c` is the *change*, NOT the close.
        close = c.get("close")
        if close is None:
            close = c.get("p")
        volume = c.get("volume")
        if volume is None:
            volume = c.get("q")
        ts = (
            c.get("t", c.get("timestamp", c.get("date", c.get("time"))))
        )
        return {
            "timestamp": _format_timestamp(ts),
            "open": c.get("open", c.get("o")),
            "high": c.get("high", c.get("h")),
            "low": c.get("low", c.get("l")),
            "close": close,
            "volume": volume,
        }
    return None


def parse_candles(data):
    """Parse any observed CSE chart payload into a clean candle list."""
    raw = _find_candle_list(data)
    if raw is None:
        return []
    candles = []
    for item in raw:
        parsed = _parse_one_candle(item)
        if parsed is not None:
            candles.append(parsed)
    return candles


def _fetch_candles(symbol: str, period_key: str) -> tuple:
    """Fetch + parse candles for a CSE period key (e.g. '6M'). Cached."""
    symbol = symbol.strip().upper()
    period_key = (period_key or "1M").upper()
    if period_key not in PERIOD_MAP:
        return None, f"Invalid period '{period_key}'. Valid: {list(PERIOD_MAP.keys())}"
    cache_key = (symbol, period_key)
    cached = _chart_cache.get(cache_key)
    if cached is not None:
        return copy.deepcopy(cached), None

    stock_id, error = _get_stock_id(symbol)
    if error:
        return None, f"Cannot get stockId for {symbol}: {error}"
    data, error = _post(
        "companyChartDataByStock",
        {"stockId": stock_id, "period": PERIOD_MAP[period_key]},
    )
    if error:
        return None, error
    candles = parse_candles(data)
    _chart_cache.set(cache_key, copy.deepcopy(candles))
    return candles, None


def fetch_daily_candles(symbol: str, lookback: str = "6M") -> tuple:
    """Raw (daily) candles for Layer 3 indicator calculation."""
    return _fetch_candles(symbol, lookback)


def get_chart_data(symbol: str, period: str = "1M") -> tuple:
    symbol = symbol.strip().upper()
    period_key = (period or "1M").upper()
    if period_key not in PERIOD_MAP:
        return None, f"Invalid period '{period_key}'. Valid: {list(PERIOD_MAP.keys())}"

    candles, error = _fetch_candles(symbol, period_key)
    if error:
        return None, error

    if period_key == "1W":
        # 1W fetches 1M of daily candles (see PERIOD_MAP note) — aggregate.
        from cse_mcp.data.indicators import resample_candles

        candles = resample_candles(candles, "1w")

    return {
        "symbol": symbol,
        "period": period_key,
        "count": len(candles),
        "candles": candles,
        "source": "cse_lk_direct",
    }, None


# ----------------------------------------------------------------------
# Detailed trades -> top gainers / losers / volume (cached, shared)
# ----------------------------------------------------------------------
def get_detailed_trades() -> tuple:
    cached = _trades_cache.get("detailed")
    if cached is not None:
        return copy.deepcopy(cached), None
    data, error = _post("detailedTrades")
    if error:
        return None, error
    try:
        trades_raw = data.get("reqDetailTrades", []) if isinstance(data, dict) else []
        results = [
            {
                "symbol": t.get("symbol"),
                "name": t.get("name"),
                "price": t.get("price"),
                "change": t.get("change"),
                "change_pct": t.get("changePercentage") or t.get("changePct"),
                "qty": t.get("qty"),
                "trades": t.get("trades"),
                "turnover": t.get("turnover"),
                "volume": t.get("volume"),
            }
            for t in trades_raw
            if isinstance(t, dict)
        ]
        _trades_cache.set("detailed", copy.deepcopy(results))
        return results, None
    except Exception as e:
        return None, f"Parse error: {e}"


def _dedupe(trades: list) -> list:
    seen, unique = set(), []
    for t in trades:
        sym = t.get("symbol")
        if sym and sym not in seen:
            seen.add(sym)
            unique.append(t)
    return unique


def get_top_gainers(limit: int = 10) -> tuple:
    trades, error = get_detailed_trades()
    if error:
        return None, error
    filtered = sorted(
        [t for t in trades if isinstance(t.get("change_pct"), (int, float))],
        key=lambda x: x["change_pct"],
        reverse=True,
    )
    return _dedupe(filtered)[:limit], None


def get_top_losers(limit: int = 10) -> tuple:
    trades, error = get_detailed_trades()
    if error:
        return None, error
    filtered = sorted(
        [t for t in trades if isinstance(t.get("change_pct"), (int, float))],
        key=lambda x: x["change_pct"],
    )
    return _dedupe(filtered)[:limit], None


def get_top_volume(limit: int = 10) -> tuple:
    trades, error = get_detailed_trades()
    if error:
        return None, error
    filtered = sorted(
        [t for t in trades if isinstance(t.get("qty"), (int, float))],
        key=lambda x: x["qty"],
        reverse=True,
    )
    return _dedupe(filtered)[:limit], None


# ----------------------------------------------------------------------
# Community-documented endpoints (GH0STH4CKER CSE API Documentation)
# ----------------------------------------------------------------------
# The linked documentation repo only documents these endpoints; it
# ships no client code. Its sample responses are sparse (some rows are
# shown as {"symbol": ..., "price": ..., ...}), so the parsers below
# are deliberately defensive: known alias keys are normalised, any
# other fields CSE returns are preserved under "extra", and rows are
# accepted inside a top-level list, under the documented wrapper key,
# or under the first list-valued key in the payload.
# ----------------------------------------------------------------------
def _first_present(row: dict, keys) -> tuple:
    """Return (value, key) for the first non-None alias present."""
    for key in keys:
        if key in row and row[key] is not None:
            return row[key], key
    return None, None


def _symbol_base(symbol) -> str:
    return str(symbol or "").strip().upper().split(".")[0]


def _normalize_symbols(symbols) -> list:
    if symbols is None:
        return []
    if isinstance(symbols, str):
        symbols = [p for p in symbols.replace(";", ",").split(",") if p.strip()]
    result, seen = [], set()
    for item in symbols or []:
        sym = str(item).strip().upper()
        if sym and sym not in seen:
            seen.add(sym)
            result.append(sym)
    return result


def _symbol_matches(row_symbol, requested: list) -> bool:
    if not requested:
        return True
    if not row_symbol:
        return False
    row_upper = str(row_symbol).strip().upper()
    row_base = _symbol_base(row_upper)
    return any(req == row_upper or _symbol_base(req) == row_base for req in requested)


def _extract_rows(data, preferred_keys=()):
    """Find the row list in a CSE payload.

    Returns a list of dicts, [] when the endpoint genuinely returned
    an empty list, or None when no list could be located at all
    (callers turn that into an "unexpected shape" error instead of
    silently reporting zero rows).
    """
    rows = None
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        for key in preferred_keys:
            if isinstance(data.get(key), list):
                rows = data[key]
                break
        if rows is None:
            for value in data.values():
                if isinstance(value, list):
                    rows = value
                    break
                if isinstance(value, dict):
                    for nested in value.values():
                        if isinstance(nested, list):
                            rows = nested
                            break
                if rows is not None:
                    break
    if rows is None:
        return None
    flattened = []
    for item in rows:
        if isinstance(item, dict):
            flattened.append(item)
        elif isinstance(item, list):
            # CSE sometimes wraps each row dict in a single-item list.
            flattened.extend(sub for sub in item if isinstance(sub, dict))
    return flattened


_PRICE_FIELD_ALIASES = {
    "symbol": ("symbol", "Symbol", "securitySymbol"),
    "name": ("name", "company", "companyName"),
    "price": ("lastTradedPrice", "price", "lastPrice", "tradedPrice", "close", "ltp"),
    "change": ("change", "priceChange"),
    "change_pct": ("changePercentage", "changePct", "percentage", "changePercent"),
    "volume": ("volume", "qty", "quantity", "tradedQuantity", "shareVolume", "tradeVolume"),
    "turnover": ("turnover", "tradeValue", "valueTraded"),
    "trades": ("trades", "tradesNo", "noOfTrades", "tradeCount"),
    "open": ("open", "openPrice"),
    "high": ("high", "highPrice"),
    "low": ("low", "lowPrice"),
    "prev_close": ("prevClose", "previousClose", "prevClosingPrice"),
}


def _normalize_price_row(row: dict) -> dict:
    result = {}
    used_keys = set()
    for out_key, aliases in _PRICE_FIELD_ALIASES.items():
        value, used_key = _first_present(row, aliases)
        used_keys.update(aliases)
        if value is None:
            continue
        result[out_key] = str(value).strip().upper() if out_key == "symbol" else value
    extra = {
        key: value
        for key, value in row.items()
        if key not in used_keys and value not in (None, "")
    }
    if extra:
        result["extra"] = extra
    return result


def _get_price_list(endpoint: str, preferred_keys, cache_key: str, symbols) -> tuple:
    requested = _normalize_symbols(symbols)
    cached = _price_list_cache.get(cache_key)
    if cached is None:
        data, error = _post(endpoint)
        if error:
            return None, error
        rows = _extract_rows(data, preferred_keys)
        if rows is None:
            return None, f"Unexpected response shape from {endpoint}: {str(data)[:300]}"
        cached = {
            "source": "cse_lk_direct",
            "endpoint": endpoint,
            "documentation": (
                "Endpoint documented by "
                "https://github.com/GH0STH4CKER/Colombo-Stock-Exchange-CSE-API-Documentation"
            ),
            "fetched_at_sri_lanka": datetime.now(SRI_LANKA_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "total_rows": len(rows),
            "rows": [_normalize_price_row(row) for row in rows],
        }
        _price_list_cache.set(cache_key, copy.deepcopy(cached))

    result = copy.deepcopy(cached)
    all_rows = result.pop("rows")
    filtered = [r for r in all_rows if _symbol_matches(r.get("symbol"), requested)]
    result["count"] = len(filtered)
    if requested:
        result["requested_symbols"] = requested
    result["rows"] = filtered
    return result, None


def get_today_share_prices(symbols=None) -> tuple:
    """All securities' today share-price rows (`todaySharePrice`).

    Pass symbols (e.g. ["LOLC", "JKH.N0000"]) to filter; matching is
    by full symbol or base symbol before the dot. Without symbols the
    full CSE list is returned.
    """
    return _get_price_list("todaySharePrice", (), "todaySharePrice", symbols)


def get_trade_summary(symbols=None) -> tuple:
    """All securities' trade-summary rows (`tradeSummary`).

    The documented wrapper key is `reqTradeSummery` (CSE spelling).
    Pass symbols to filter by full/base symbol; without symbols the
    full CSE list is returned.
    """
    return _get_price_list(
        "tradeSummary", ("reqTradeSummery", "reqTradeSummary"), "tradeSummary", symbols
    )


# category -> (endpoint, documented wrapper keys)
ANNOUNCEMENT_CATEGORIES = {
    "financial": ("getFinancialAnnouncement", ("reqFinancialAnnouncemnets", "reqFinancialAnnouncements")),
    "circular": ("circularAnnouncement", ("reqCircularAnnouncement",)),
    "directive": ("directiveAnnouncement", ("reqDirectiveAnnouncement",)),
    "approved": ("approvedAnnouncement", ("approvedAnnouncements",)),
    "new_listings": (
        "getNewListingsRelatedNoticesAnnouncements",
        ("newListingRelatedAnnouncements",),
    ),
    "buy_in_board": ("getBuyInBoardAnnouncements", ("buyInBoardAnnouncements",)),
    "non_compliance": (
        "getNonComplianceAnnouncements",
        ("nonComplianceAnnouncements",),
    ),
    "covid": ("getCOVIDAnnouncements", ("covidAnnouncements",)),
}
VALID_ANNOUNCEMENT_CATEGORIES = tuple(ANNOUNCEMENT_CATEGORIES.keys())

_ANNOUNCEMENT_CATEGORY_ALIASES = {
    "financial_announcements": "financial",
    "circular_announcements": "circular",
    "directive_announcements": "directive",
    "approved_announcements": "approved",
    "new_listing": "new_listings",
    "new_listings_related_notices": "new_listings",
    "buy_in_board_announcements": "buy_in_board",
    "non_compliance_announcements": "non_compliance",
    "noncompliance": "non_compliance",
    "covid_announcements": "covid",
}


def _normalize_announcement_category(category) -> str:
    cat = str(category or "financial").strip().lower().replace("-", "_").replace(" ", "_")
    return _ANNOUNCEMENT_CATEGORY_ALIASES.get(cat, cat)


_ANNOUNCEMENT_FIELD_ALIASES = {
    "symbol": ("symbol", "Symbol", "stockSymbol", "securitySymbol"),
    "company": ("company", "companyName", "name"),
    "title": ("fileText", "title", "subject", "announcementTitle", "heading"),
    "date": ("announcementDate", "date", "publishedDate", "createdDate", "fileDate", "tradeDate"),
    "url": ("url", "link", "fileUrl", "pdfUrl", "filePath", "path"),
    "text": ("description", "content", "body", "message", "text", "details"),
}


def _normalize_announcement(row: dict) -> dict:
    result = {}
    used_keys = set()
    for out_key, aliases in _ANNOUNCEMENT_FIELD_ALIASES.items():
        value, _used_key = _first_present(row, aliases)
        used_keys.update(aliases)
        if value is None:
            continue
        if out_key == "symbol":
            value = str(value).strip().upper()
        result[out_key] = value
    if "date" in result:
        converted = _epoch_ms_to_sri_lanka(result["date"])
        result["date_sri_lanka"] = converted or result["date"]
    extra = {
        key: value
        for key, value in row.items()
        if key not in used_keys and value not in (None, "")
    }
    if extra:
        result["extra"] = extra
    return result


def _announcement_matches(row: dict, symbol) -> bool:
    if not symbol:
        return True
    requested = str(symbol).strip().upper()
    if _symbol_matches(row.get("symbol"), [requested]):
        return True
    company = str(row.get("company") or "").upper()
    return bool(requested and requested in company)


def get_announcements(category: str = "financial", limit: int = 10, symbol: str = None) -> tuple:
    """CSE announcement list for one documented category.

    Categories: financial, circular, directive, approved, new_listings,
    buy_in_board, non_compliance, covid. Rows keep CSE's own order
    (assumed newest-first by the portal). `symbol` optionally filters
    client-side by symbol base (financial rows carry a symbol field)
    or by company-name text.
    """
    cat = _normalize_announcement_category(category)
    if cat not in ANNOUNCEMENT_CATEGORIES:
        return None, (
            f"Invalid announcement category '{category}'. "
            f"Valid: {', '.join(VALID_ANNOUNCEMENT_CATEGORIES)}"
        )
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 10
    limit = max(1, min(limit, 50))

    cached = _announcements_cache.get(cat)
    if cached is None:
        endpoint, preferred_keys = ANNOUNCEMENT_CATEGORIES[cat]
        data, error = _post(endpoint)
        if error:
            return None, error
        rows = _extract_rows(data, preferred_keys)
        if rows is None:
            return None, f"Unexpected response shape from {endpoint}: {str(data)[:300]}"
        cached = {
            "source": "cse_lk_direct",
            "category": cat,
            "endpoint": endpoint,
            "documentation": (
                "Endpoint documented by "
                "https://github.com/GH0STH4CKER/Colombo-Stock-Exchange-CSE-API-Documentation"
            ),
            "fetched_at_sri_lanka": datetime.now(SRI_LANKA_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "total_rows": len(rows),
            "announcements": [_normalize_announcement(row) for row in rows],
        }
        _announcements_cache.set(cat, copy.deepcopy(cached))

    result = copy.deepcopy(cached)
    all_rows = result.pop("announcements")
    filtered = [r for r in all_rows if _announcement_matches(r, symbol)]
    result["count"] = len(filtered[:limit])
    if symbol:
        result["symbol_filter"] = str(symbol).strip().upper()
    result["announcements"] = filtered[:limit]
    return result, None
