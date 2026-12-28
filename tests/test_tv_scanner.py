import unittest
from unittest.mock import MagicMock, patch

from cse_mcp.data import tv_scanner


def fake_row(**overrides):
    """Build a scanner `d` row aligned with BASE_COLUMNS order."""
    defaults = {
        "close": 546.5, "open": 549.0, "high": 552.0, "low": 544.0, "volume": 12345,
        "rsi": 42.5, "macd": -1.25, "macd_signal": -0.75,
        "stoch_k": 35.0, "stoch_d": 38.0, "cci_20": -40.0, "adx": 22.0,
        "mom": -2.5, "ao": -1.1,
        "ema_10": 548.0, "ema_20": 550.0, "ema_50": 555.0, "ema_200": 520.0,
        "sma_10": 547.0, "sma_20": 549.0, "sma_50": 554.0, "sma_200": 518.0,
        "vwma": 549.0, "hull": 547.5,
        "bb_upper": 580.0, "bb_middle": 550.0, "bb_lower": 520.0,
        "recommend_all": -0.3, "recommend_other": -0.2, "recommend_ma": -0.4,
    }
    defaults.update(overrides)
    return [defaults[key] for _col, key in tv_scanner.BASE_COLUMNS]


def fake_payload(symbols_rows):
    return {
        "totalCount": len(symbols_rows),
        "data": [{"s": s, "d": d} for s, d in symbols_rows],
    }


class TestPayload(unittest.TestCase):
    def test_payload_shape_daily(self):
        p = tv_scanner.build_payload(["LOLC.N0000"], "1d")
        self.assertEqual(p["symbols"]["tickers"], ["CSELK:LOLC.N0000"])
        self.assertIn("RSI", p["columns"])
        self.assertIn("Recommend.All", p["columns"])

    def test_payload_weekly_suffix(self):
        cols = tv_scanner.build_payload(["JKH.N0000"], "1w")["columns"]
        self.assertIn("RSI|1W", cols)
        self.assertNotIn("RSI", cols)

    def test_invalid_interval(self):
        _data, error = tv_scanner.scan_indicators(["LOLC.N0000"], "bogus")
        self.assertIn("Invalid interval", error)


class TestParse(unittest.TestCase):
    def setUp(self):
        tv_scanner.clear_cache()
        tv_scanner.MIN_GAP_SEC = 0

    def test_parse_single_row(self):
        payload = fake_payload([("CSELK:LOLC.N0000", fake_row())])
        result = tv_scanner.parse_scan_response(payload, ["LOLC.N0000"], "1d")
        item = result["LOLC.N0000"]
        self.assertEqual(item["source"], "tradingview_scanner")
        self.assertAlmostEqual(item["oscillators"]["rsi"], 42.5)
        self.assertAlmostEqual(item["price"]["close"], 546.5)
        self.assertAlmostEqual(item["bollinger_bands"]["width"], 60.0)
        self.assertAlmostEqual(item["oscillators"]["macd_hist"], -0.5)
        # recommend_all = -0.3 -> SELL
        self.assertEqual(item["summary"]["recommendation"], "SELL")

    def test_missing_symbol_gets_error_entry(self):
        payload = fake_payload([("CSELK:JKH.N0000", fake_row())])
        result = tv_scanner.parse_scan_response(payload, ["LOLC.N0000", "JKH.N0000"], "1d")
        self.assertIn("error", result["LOLC.N0000"])
        self.assertNotIn("error", result["JKH.N0000"])

    def test_recommendation_thresholds(self):
        cases = [
            (0.9, "STRONG_BUY"), (0.3, "BUY"), (0.0, "NEUTRAL"),
            (-0.3, "SELL"), (-0.9, "STRONG_SELL"), (None, None),
        ]
        for score, expected in cases:
            got = tv_scanner._recommendation_from_score(score)
            if expected is None:
                self.assertIsNone(got)
            else:
                self.assertEqual(got["recommendation"], expected)


class TestScanHttp(unittest.TestCase):
    def setUp(self):
        tv_scanner.clear_cache()
        tv_scanner.MIN_GAP_SEC = 0

    def test_scan_one_success_via_mock(self):
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = fake_payload([("CSELK:LOLC.N0000", fake_row())])
        with patch.object(tv_scanner.requests, "post", return_value=mock_resp) as post:
            data, error = tv_scanner.scan_one("LOLC.N0000", "1d")
        self.assertIsNone(error)
        self.assertEqual(data["oscillators"]["rsi"], 42.5)
        # exactly ONE direct POST (no tradingview_ta)
        post.assert_called_once()
        self.assertEqual(post.call_args[0][0], tv_scanner.SCANNER_URL)

    def test_scan_retries_on_429_then_gives_up(self):
        mock_resp = MagicMock(status_code=429, text="rate limited", headers={})
        with patch.object(tv_scanner.requests, "post", return_value=mock_resp) as post, \
             patch.object(tv_scanner.time, "sleep", lambda *_a, **_k: None):
            _data, error = tv_scanner.scan_indicators(["LOLC.N0000"], "1d")
        self.assertIn("rate-limited", error)
        self.assertEqual(post.call_count, tv_scanner.MAX_RETRIES)

    def test_cache_avoids_second_post(self):
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = fake_payload([("CSELK:LOLC.N0000", fake_row())])
        with patch.object(tv_scanner.requests, "post", return_value=mock_resp) as post:
            tv_scanner.scan_one("LOLC.N0000", "1d")
            tv_scanner.scan_one("LOLC.N0000", "1d")
        post.assert_called_once()


if __name__ == "__main__":
    unittest.main()
