import unittest
from unittest.mock import patch

from cse_mcp.data import tv_api

from conftest import make_candles


def scanner_public(symbol="LOLC.N0000"):
    return {
        "symbol": symbol, "interval": "1d", "source": "tradingview_scanner",
        "summary": {"recommendation": "BUY", "buy": 18, "neutral": 5, "sell": 7},
        "price": {"close": 546.5, "open": 549.0, "high": 552.0, "low": 544.0, "volume": 100},
        "oscillators": {"rsi": 55.0, "rsi_prev": None, "macd": 1.0, "macd_signal": 0.5,
                        "macd_hist": 0.5, "stoch_k": 60.0, "stoch_d": 55.0, "cci_20": 20.0,
                        "adx": 25.0, "mom": 2.0, "ao": 1.0,
                        "summary": {"recommendation": "BUY", "buy": 8, "neutral": 3, "sell": 4}},
        "moving_averages": {"ema_10": 545.0, "ema_20": 544.0, "ema_50": 540.0, "ema_200": 520.0,
                            "sma_10": 545.0, "sma_20": 543.0, "sma_50": 539.0, "sma_200": 519.0,
                            "vwma": 546.0, "hull": 547.0,
                            "summary": {"recommendation": "BUY", "buy": 10, "neutral": 2, "sell": 3}},
        "bollinger_bands": {"upper": 580.0, "middle": 550.0, "lower": 520.0, "width": 60.0},
    }


class TestHybridSingle(unittest.TestCase):
    def test_scanner_success_no_fallback(self):
        with patch.object(tv_api.tv_scanner, "scan_one", return_value=(scanner_public(), None)):
            data, error = tv_api.get_indicators("LOLC.N0000", "1d", "auto")
        self.assertIsNone(error)
        self.assertEqual(data["source"], "tradingview_scanner")
        self.assertNotIn("fallback_reason", data)

    def test_scanner_failure_falls_back_to_local(self):
        candles = make_candles(260)
        with patch.object(tv_api.tv_scanner, "scan_one", return_value=(None, "HTTP 429 rate-limited")), \
             patch.object(tv_api.cse_api, "fetch_daily_candles", return_value=(candles, None)):
            data, error = tv_api.get_indicators("LOLC.N0000", "1d", "auto")
        self.assertIsNone(error)
        self.assertEqual(data["source"], "local_calculation")
        self.assertIn("429", data["fallback_reason"])
        self.assertIsNotNone(data["oscillators"]["rsi"])

    def test_tradingview_only_mode_never_falls_back(self):
        with patch.object(tv_api.tv_scanner, "scan_one", return_value=(None, "HTTP 429")):
            data, error = tv_api.get_indicators("LOLC.N0000", "1d", "tradingview")
        self.assertIsNone(data)
        self.assertIn("429", error)

    def test_local_mode_skips_scanner(self):
        candles = make_candles(260)
        with patch.object(tv_api.tv_scanner, "scan_one", side_effect=AssertionError("scanner must not be called")), \
             patch.object(tv_api.cse_api, "fetch_daily_candles", return_value=(candles, None)):
            data, error = tv_api.get_indicators("LOLC.N0000", "1d", "local")
        self.assertIsNone(error)
        self.assertEqual(data["source"], "local_calculation")

    def test_local_intraday_rejected_with_guidance(self):
        data, error = tv_api.get_indicators("LOLC.N0000", "5m", "local")
        self.assertIsNone(data)
        self.assertIn("does not support intraday", error)

    def test_invalid_interval_and_source(self):
        _d, e1 = tv_api.get_indicators("LOLC.N0000", "bogus", "auto")
        self.assertIn("Invalid interval", e1)
        _d, e2 = tv_api.get_indicators("LOLC.N0000", "1d", "yahoo")
        self.assertIn("Invalid source", e2)


class TestHybridBulk(unittest.TestCase):
    def test_bulk_one_scanner_call_and_partial_fallback(self):
        candles = make_candles(260)
        scanned = {
            "LOLC.N0000": scanner_public("LOLC.N0000"),
            "JKH.N0000": {"error": "No data returned"},
        }
        with patch.object(tv_api.tv_scanner, "scan_indicators", return_value=(scanned, None)) as scan, \
             patch.object(tv_api.cse_api, "fetch_daily_candles", return_value=(candles, None)):
            data, error = tv_api.get_bulk_indicators(["LOLC.N0000", "JKH.N0000"], "1d", "auto")
        self.assertIsNone(error)
        scan.assert_called_once()  # ONE POST for the whole watchlist
        self.assertEqual(data["LOLC.N0000"]["source"], "tradingview_scanner")
        self.assertEqual(data["JKH.N0000"]["source"], "local_calculation")
        self.assertEqual(data["LOLC.N0000"]["recommendation"], "BUY")

    def test_screen_by_rsi_with_local_mode(self):
        candles = make_candles(260)
        with patch.object(tv_api.cse_api, "fetch_daily_candles", return_value=(candles, None)):
            data, error = tv_api.screen_by_rsi(["LOLC.N0000"], 0, 100, "1d", "local")
        self.assertIsNone(error)
        self.assertIn("LOLC.N0000", data)

    def test_screen_weekly_local_resamples(self):
        candles = make_candles(260)
        with patch.object(tv_api.cse_api, "fetch_daily_candles", return_value=(candles, None)):
            data, error = tv_api.get_indicators("LOLC.N0000", "1w", "local")
        self.assertIsNone(error)
        self.assertLess(data["candle_count"], 260)  # weekly aggregation happened


if __name__ == "__main__":
    unittest.main()
