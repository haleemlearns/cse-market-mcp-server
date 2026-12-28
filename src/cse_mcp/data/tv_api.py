"""Hybrid technical-analysis layer (Layer 2 + Layer 3 orchestrator).

Data-source strategy for every indicator request:
  source="auto" (default)
      1. Layer 2: TradingView Scanner DIRECT (tv_scanner.py) — one POST,
         real TradingView values.
      2. If Layer 2 fails for a symbol (429 / network / no data):
         Layer 3: local calculation (indicators.py) from CSE candles.
         The response is labelled source="local_calculation" and carries
         a "fallback_reason" so the AI/user knows exactly what happened.
  source="tradingview"
      Layer 2 only — error if TradingView is unreachable (no fallback).
  source="local"
      Layer 3 only — skip TradingView entirely (good for testing the
      fallback engine, or when you want values computed purely from
      cse.lk candles you can audit yourself).

Public function signatures and response shapes are backwards compatible
with the original tradingview_ta-based implementation; the only new
fields are additive ("source", optional "fallback_reason",
"candle_count" in local mode).
"""

from cse_mcp.data import cse_api, indicators, tv_scanner

EXCHANGE = tv_scanner.EXCHANGE
SCREENER = tv_scanner.SCREENER

# Backwards-compatible name: previously mapped to tradingview_ta
# Interval enum members. Now maps interval -> scanner column suffix.
INTERVAL_MAP = dict(tv_scanner.INTERVAL_SUFFIX)
VALID_INTERVALS = tv_scanner.VALID_INTERVALS
VALID_SOURCES = ("auto", "tradingview", "local")

INTRADAY_INTERVALS = {"1m", "5m", "15m", "30m", "1h", "2h", "4h"}
DEFAULT_INTERVAL = "1d"

# Bulk summary subset (same keys as the original implementation, plus
# an additive per-symbol "source").
def _bulk_summary(public, symbol, interval):
    if "error" in public:
        return {"error": public["error"]}
    ind = public.get("oscillators", {})
    ma = public.get("moving_averages", {})
    price = public.get("price", {})
    bb = public.get("bollinger_bands", {})
    summary = public.get("summary", {})
    return {
        "recommendation": summary.get("recommendation"),
        "buy": summary.get("buy"),
        "neutral": summary.get("neutral"),
        "sell": summary.get("sell"),
        "rsi": ind.get("rsi"),
        "macd": ind.get("macd"),
        "macd_signal": ind.get("macd_signal"),
        "close": price.get("close"),
        "volume": price.get("volume"),
        "bb_upper": bb.get("upper"),
        "bb_lower": bb.get("lower"),
        "ema_20": ma.get("ema_20"),
        "sma_50": ma.get("sma_50"),
        "source": public.get("source"),
        "interval": interval,
    }


def _local_indicators(symbol, interval):
    """Layer 3 for one symbol: CSE candles -> local indicator engine."""
    if interval in INTRADAY_INTERVALS:
        return None, (
            f"Local calculation does not support intraday interval '{interval}': "
            "CSE chart data is daily. Use interval '1d', '1w' or '1M' for local "
            "mode, or source='tradingview' for intraday TradingView values."
        )
    lookback = "1Y" if interval in ("1w", "1M") else "6M"
    candles, error = cse_api.fetch_daily_candles(symbol, lookback)
    if error:
        return None, f"Layer 3 (local) failed: {error}"
    if interval in ("1w", "1M"):
        candles = indicators.resample_candles(candles, interval)
    data, error = indicators.compute_indicators(candles, symbol, interval)
    if error:
        return None, f"Layer 3 (local) failed: {error}"
    return data, None


def get_indicators(symbol: str, interval: str = DEFAULT_INTERVAL, source: str = "auto") -> tuple:
    """Full technical analysis for one CSE symbol (hybrid, see module docstring)."""
    symbol = (symbol or "").strip().upper()
    if not symbol:
        return None, "symbol is required"
    if interval not in VALID_INTERVALS:
        return None, f"Invalid interval '{interval}'. Valid: {VALID_INTERVALS}"
    if source not in VALID_SOURCES:
        return None, f"Invalid source '{source}'. Valid: {list(VALID_SOURCES)}"

    scanner_error = None
    if source in ("auto", "tradingview"):
        data, scanner_error = tv_scanner.scan_one(symbol, interval)
        if data is not None:
            return data, None
        if source == "tradingview":
            return None, scanner_error

    # auto + scanner failed, or explicit local
    data, local_error = _local_indicators(symbol, interval)
    if data is not None:
        if scanner_error:
            data = dict(data)
            data["fallback_reason"] = f"TradingView scanner unavailable: {scanner_error}"
        return data, None

    if scanner_error:
        return None, f"Layer 2 (TradingView) failed: {scanner_error} | {local_error}"
    return None, local_error


def get_bulk_indicators(symbols: list, interval: str = DEFAULT_INTERVAL, source: str = "auto") -> tuple:
    """Summary indicators for many symbols. Layer 2 = ONE scanner POST;
    in auto mode any symbol the scanner missed falls back to Layer 3."""
    symbols = [s.strip().upper() for s in (symbols or []) if s and s.strip()]
    if not symbols:
        return None, "symbols list is required"
    if interval not in VALID_INTERVALS:
        return None, f"Invalid interval '{interval}'. Valid: {VALID_INTERVALS}"
    if source not in VALID_SOURCES:
        return None, f"Invalid source '{source}'. Valid: {list(VALID_SOURCES)}"

    results = {}
    scanner_error = None
    missing = list(symbols)

    if source in ("auto", "tradingview"):
        scanned, scanner_error = tv_scanner.scan_indicators(symbols, interval)
        if scanned is not None:
            missing = []
            for symbol in symbols:
                public = scanned.get(symbol, {})
                if "error" in public:
                    if source == "auto":
                        missing.append(symbol)
                    else:
                        results[symbol] = {"error": public["error"]}
                else:
                    results[symbol] = _bulk_summary(public, symbol, interval)
        elif source == "tradingview":
            return None, scanner_error

    if source == "local":
        missing = list(symbols)

    for symbol in missing:
        data, local_error = _local_indicators(symbol, interval)
        if data is not None:
            results[symbol] = _bulk_summary(data, symbol, interval)
        else:
            results[symbol] = {
                "error": (
                    f"{local_error}"
                    + (f" (TradingView also failed: {scanner_error})" if scanner_error else "")
                )
            }

    # Preserve caller order in the returned dict
    ordered = {symbol: results[symbol] for symbol in symbols if symbol in results}
    return ordered, None


def screen_by_recommendation(symbols: list, recommendation: str, interval: str = DEFAULT_INTERVAL, source: str = "auto") -> tuple:
    bulk, error = get_bulk_indicators(symbols, interval, source)
    if error:
        return None, error
    target = (recommendation or "").upper()
    return {
        sym: data
        for sym, data in bulk.items()
        if isinstance(data, dict)
        and str(data.get("recommendation", "")).upper() == target
    }, None


def screen_by_rsi(symbols: list, min_rsi: float = 0, max_rsi: float = 100, interval: str = DEFAULT_INTERVAL, source: str = "auto") -> tuple:
    bulk, error = get_bulk_indicators(symbols, interval, source)
    if error:
        return None, error
    return {
        sym: data
        for sym, data in bulk.items()
        if isinstance(data, dict)
        and isinstance(data.get("rsi"), (int, float))
        and min_rsi <= data["rsi"] <= max_rsi
    }, None
