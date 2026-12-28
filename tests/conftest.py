import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

# Never actually sleep for scanner pacing during tests
os.environ.setdefault("TV_MIN_GAP_SEC", "0")


def make_candles(n=260, start=100.0, drift=0.15):
    """Deterministic synthetic daily candles (uptrend with wiggle)."""
    candles = []
    price = start
    for i in range(n):
        wiggle = ((i * 37) % 11) - 5  # deterministic pseudo-wiggle
        open_ = price
        close = price + drift + wiggle * 0.4
        high = max(open_, close) + 1.2
        low = min(open_, close) - 1.2
        candles.append(
            {
                "timestamp": f"2025-01-{(i % 28) + 1:02d}T00:00:00+00:00" if i < 28 else None,
                "open": round(open_, 4),
                "high": round(high, 4),
                "low": round(low, 4),
                "close": round(close, 4),
                "volume": 1000 + i,
            }
        )
        price = close
    # give every candle a strictly increasing (unique-day) timestamp string
    import datetime as _dt

    base = _dt.date(2024, 1, 1)
    for i, c in enumerate(candles):
        c["timestamp"] = (base + _dt.timedelta(days=i)).isoformat()
    return candles
