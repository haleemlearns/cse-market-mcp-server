"""Layer 3: dependency-free technical indicator engine.

Computes RSI (Wilder), MACD, EMA, SMA, Bollinger Bands, Stochastic and
CCI from OHLCV candles fetched from CSE (Layer 1). The formulas match
the standard definitions used by pandas-ta / TradingView, but are
implemented in pure Python so this layer works even when:

* TradingView's scanner endpoint rate-limits / blocks us (HTTP 429), or
* optional heavy dependencies (pandas / pandas-ta) are unavailable --
  note pandas-ta currently requires Python >= 3.12 on PyPI, so it cannot
  be a hard dependency for this server.

The public output shape intentionally mirrors the old tradingview_ta
shape so MCP clients (and the LLM prompts in the README) keep working
whether the data came from Layer 2 (scanner) or Layer 3 (local). The
only additive fields are ``source`` (``tradingview_scanner`` /
``local_calculation``) and, on fallback, ``fallback_reason``.
"""

import math
import statistics
from datetime import datetime, timezone


# ----------------------------------------------------------------------
# Series helpers (each returns a list aligned with the input, with
# None in the warm-up period where the indicator is undefined)
# ----------------------------------------------------------------------
def sma(values, period):
    out = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    window_sum = sum(values[:period])
    out[period - 1] = window_sum / period
    for i in range(period, len(values)):
        window_sum += values[i] - values[i - period]
        out[i] = window_sum / period
    return out


def ema(values, period):
    """Exponential moving average, seeded with SMA of the first period."""
    out = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    k = 2.0 / (period + 1)
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    prev = seed
    for i in range(period, len(values)):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def rsi(closes, period=14):
    """Relative Strength Index using Wilder's smoothing (standard)."""
    out = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains, losses = [], []
    for i in range(1, period + 1):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    def _value(ag, al):
        if al == 0:
            return 100.0 if ag > 0 else 50.0
        return 100.0 - 100.0 / (1.0 + ag / al)

    out[period] = _value(avg_gain, avg_loss)
    for i in range(period + 1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gain = max(delta, 0.0)
        loss = max(-delta, 0.0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        out[i] = _value(avg_gain, avg_loss)
    return out


def macd(closes, fast=12, slow=26, signal=9):
    """Returns (macd_line, signal_line, histogram), each a series."""
    n = len(closes)
    ema_fast = ema(closes, fast)
    ema_slow = ema(closes, slow)
    line = [None] * n
    for i in range(n):
        if ema_fast[i] is not None and ema_slow[i] is not None:
            line[i] = ema_fast[i] - ema_slow[i]
    # Signal line = EMA of macd line over its valid region.
    valid = [v for v in line if v is not None]
    signal_series = [None] * n
    hist = [None] * n
    if len(valid) >= signal:
        sig = ema(valid, signal)
        j = 0
        for i in range(n):
            if line[i] is None:
                continue
            if sig[j] is not None:
                signal_series[i] = sig[j]
                hist[i] = line[i] - sig[j]
            j += 1
    return line, signal_series, hist


def bollinger(closes, period=20, mult=2.0):
    """Returns (upper, middle, lower) series. Population stdev (as pandas-ta)."""
    n = len(closes)
    upper = [None] * n
    middle = [None] * n
    lower = [None] * n
    if len(closes) < period:
        return upper, middle, lower
    mid = sma(closes, period)
    for i in range(period - 1, n):
        window = closes[i - period + 1 : i + 1]
        sd = statistics.pstdev(window)
        middle[i] = mid[i]
        upper[i] = mid[i] + mult * sd
        lower[i] = mid[i] - mult * sd
    return upper, middle, lower


def stochastic(highs, lows, closes, k_period=14, d_period=3):
    """Returns (%K, %D) series."""
    n = len(closes)
    k_raw = [None] * n
    for i in range(k_period - 1, n):
        hh = max(highs[i - k_period + 1 : i + 1])
        ll = min(lows[i - k_period + 1 : i + 1])
        if hh == ll:
            k_raw[i] = 50.0
        else:
            k_raw[i] = 100.0 * (closes[i] - ll) / (hh - ll)
    d = sma([v if v is not None else 0.0 for v in k_raw], d_period)
    d_series = [
        d[i] if k_raw[i] is not None and i >= k_period + d_period - 2 else None
        for i in range(n)
    ]
    return k_raw, d_series


def cci(highs, lows, closes, period=20):
    n = len(closes)
    out = [None] * n
    if n < period:
        return out
    tp = [(highs[i] + lows[i] + closes[i]) / 3.0 for i in range(n)]
    ma = sma(tp, period)
    for i in range(period - 1, n):
        mean_dev = sum(abs(tp[j] - ma[i]) for j in range(i - period + 1, i + 1)) / period
        if mean_dev == 0:
            out[i] = 0.0
        else:
            out[i] = (tp[i] - ma[i]) / (0.015 * mean_dev)
    return out


def last(series):
    for v in reversed(series):
        if v is not None:
            return v
    return None


def _last_two(series):
    vals = [v for v in series if v is not None]
    if not vals:
        return None, None
    if len(vals) == 1:
        return vals[-1], None
    return vals[-1], vals[-2]


# ----------------------------------------------------------------------
# Candle resampling (daily -> weekly / monthly) for multi-timeframe
# local calculation. Input candles: dicts like cse_api output with at
# least timestamp/open/high/low/close/volume keys.
# ----------------------------------------------------------------------
def _candle_timestamp_key(ts):
    """Best-effort sortable key for a candle timestamp."""
    if isinstance(ts, (int, float)):
        return float(ts)
    if isinstance(ts, str):
        try:
            return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return ts  # lexical sort works for YYYY-MM-DD strings
    return 0


def _bucket_key(ts, interval):
    key = _candle_timestamp_key(ts)
    if isinstance(key, (int, float)):
        dt = datetime.fromtimestamp(key, tz=timezone.utc)
    else:
        return key
    if interval == "1w":
        iso = dt.isocalendar()
        return (iso[0], iso[1])
    return (dt.year, dt.month)  # 1M


def resample_candles(candles, interval):
    """Aggregate daily candles into weekly (1w) or monthly (1M) candles."""
    if interval not in ("1w", "1M") or len(candles) < 2:
        return list(candles)
    ordered = sorted(candles, key=lambda c: _candle_timestamp_key(c.get("timestamp")))
    buckets = []
    current_key = None
    for candle in ordered:
        key = _bucket_key(candle.get("timestamp"), interval)
        if key != current_key:
            current_key = key
            buckets.append(
                {
                    "timestamp": candle.get("timestamp"),
                    "open": candle.get("open"),
                    "high": candle.get("high"),
                    "low": candle.get("low"),
                    "close": candle.get("close"),
                    "volume": candle.get("volume") or 0,
                }
            )
        else:
            b = buckets[-1]
            if candle.get("high") is not None:
                b["high"] = (
                    max(b["high"], candle["high"]) if b["high"] is not None else candle["high"]
                )
            if candle.get("low") is not None:
                b["low"] = (
                    min(b["low"], candle["low"]) if b["low"] is not None else candle["low"]
                )
            b["close"] = candle.get("close")
            b["volume"] = (b["volume"] or 0) + (candle.get("volume") or 0)
    return buckets


# ----------------------------------------------------------------------
# Recommendation heuristic for the local engine.
# NOTE: this is our transparent rules-based summary, NOT TradingView's
# exact proprietary rating. It exists so screen_by_recommendation works
# identically in fallback mode.
# ----------------------------------------------------------------------
def _heuristic_summary(price, rsi_v, macd_hist_v, stoch_k, stoch_d, cci_v, ma_values):
    buy = sell = neutral = 0
    # Oscillators
    if rsi_v is not None:
        if rsi_v < 30:
            buy += 1
        elif rsi_v > 70:
            sell += 1
        else:
            neutral += 1
    if macd_hist_v is not None:
        if macd_hist_v > 0:
            buy += 1
        elif macd_hist_v < 0:
            sell += 1
        else:
            neutral += 1
    if stoch_k is not None and stoch_d is not None:
        if stoch_k > stoch_d and stoch_k < 80:
            buy += 1
        elif stoch_k < stoch_d and stoch_k > 20:
            sell += 1
        else:
            neutral += 1
    if cci_v is not None:
        if cci_v < -100:
            buy += 1
        elif cci_v > 100:
            sell += 1
        else:
            neutral += 1
    # Moving averages: price above MA = buy vote, below = sell vote
    if price is not None:
        for ma_v in ma_values.values():
            if ma_v is None:
                continue
            if price > ma_v:
                buy += 1
            elif price < ma_v:
                sell += 1
            else:
                neutral += 1
    score = buy - sell
    if score >= 4:
        rec = "STRONG_BUY"
    elif score >= 1:
        rec = "BUY"
    elif score <= -4:
        rec = "STRONG_SELL"
    elif score <= -1:
        rec = "SELL"
    else:
        rec = "NEUTRAL"
    return {"recommendation": rec, "buy": buy, "neutral": neutral, "sell": sell}


# ----------------------------------------------------------------------
# Main entry point
# ----------------------------------------------------------------------
def compute_indicators(candles, symbol, interval="1d"):
    """Compute the public indicator dict from OHLCV candles.

    Returns (data, None) or (None, error). Candles must contain at
    least ~35 valid closes for meaningful RSI/MACD(9); EMA200/SMA200
    simply come back None when there is not enough history (same
    behaviour as a newly-listed stock on TradingView).
    """
    clean = []
    for c in candles or []:
        close = c.get("close")
        if close is None:
            continue
        try:
            clean.append(
                {
                    "timestamp": c.get("timestamp"),
                    "open": c.get("open"),
                    "high": c.get("high") if c.get("high") is not None else close,
                    "low": c.get("low") if c.get("low") is not None else close,
                    "close": float(close),
                    "volume": c.get("volume"),
                }
            )
        except (TypeError, ValueError):
            continue
    clean.sort(key=lambda c: _candle_timestamp_key(c.get("timestamp")))

    if len(clean) < 35:
        return None, (
            f"Not enough candle history for {symbol} to calculate indicators "
            f"(got {len(clean)} candles, need at least 35 daily candles). "
            "The stock may be newly listed or CSE chart data is unavailable."
        )

    closes = [c["close"] for c in clean]
    highs = [c["high"] for c in clean]
    lows = [c["low"] for c in clean]

    rsi_s = rsi(closes, 14)
    rsi_v, rsi_prev = _last_two(rsi_s)
    macd_line, macd_signal_s, macd_hist_s = macd(closes)
    stoch_k_s, stoch_d_s = stochastic(highs, lows, closes)
    cci_s = cci(highs, lows, closes)
    bb_u, bb_m, bb_l = bollinger(closes, 20, 2.0)

    mas = {
        "ema_10": last(ema(closes, 10)),
        "ema_20": last(ema(closes, 20)),
        "ema_50": last(ema(closes, 50)),
        "ema_200": last(ema(closes, 200)),
        "sma_10": last(sma(closes, 10)),
        "sma_20": last(sma(closes, 20)),
        "sma_50": last(sma(closes, 50)),
        "sma_200": last(sma(closes, 200)),
    }
    price = closes[-1]
    summary = _heuristic_summary(
        price, rsi_v, last(macd_hist_s), last(stoch_k_s), last(stoch_d_s), last(cci_s), mas
    )
    bb_upper, bb_lower = last(bb_u), last(bb_l)

    data = {
        "symbol": symbol,
        "interval": interval,
        "source": "local_calculation",
        "summary": summary,
        "price": {
            "close": price,
            "open": clean[-1].get("open"),
            "high": clean[-1].get("high"),
            "low": clean[-1].get("low"),
            "volume": clean[-1].get("volume"),
        },
        "oscillators": {
            "rsi": rsi_v,
            "rsi_prev": rsi_prev,
            "macd": last(macd_line),
            "macd_signal": last(macd_signal_s),
            "macd_hist": last(macd_hist_s),
            "stoch_k": last(stoch_k_s),
            "stoch_d": last(stoch_d_s),
            "cci_20": last(cci_s),
            "adx": None,  # not calculated locally; TradingView layer provides it
            "mom": None,
            "ao": None,
            "summary": {"recommendation": summary["recommendation"], "buy": summary["buy"], "neutral": summary["neutral"], "sell": summary["sell"]},
        },
        "moving_averages": {
            **mas,
            "vwma": None,
            "hull": None,
            "summary": {"recommendation": summary["recommendation"], "buy": summary["buy"], "neutral": summary["neutral"], "sell": summary["sell"]},
        },
        "bollinger_bands": {
            "upper": bb_upper,
            "middle": last(bb_m),
            "lower": bb_lower,
            "width": (
                round(bb_upper - bb_lower, 4)
                if (bb_upper is not None and bb_lower is not None)
                else None
            ),
        },
        "candle_count": len(clean),
    }
    # math import kept for future ADX work / sanity; referenced to avoid lint noise
    _ = math.nan
    return data, None
