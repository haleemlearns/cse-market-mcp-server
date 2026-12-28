import unittest
from unittest.mock import MagicMock, patch

from cse_mcp.data import cse_api


class TestCandleParsing(unittest.TestCase):
    def test_compact_documented_shape(self):
        # Shape from GH0STH4CKER CSE API docs (index.html):
        # {"reqTradeSummery": {"chartData": [{"h","l","o","p","c","pc","q","t"}]}}
        payload = {
            "reqTradeSummery": {
                "chartData": [
                    {"h": 562.0, "l": 562.0, "o": None, "s": 51866050, "q": 32,
                     "p": 562.0, "c": 1.75, "pc": 0.3123, "t": 1762401600377, "n": None, "id": 51866050},
                    {"h": 570.0, "l": 555.0, "o": 560.0, "q": 100,
                     "p": 568.0, "c": 6.0, "pc": 1.07, "t": 1762488000377},
                ]
            }
        }
        candles = cse_api.parse_candles(payload)
        self.assertEqual(len(candles), 2)
        self.assertEqual(candles[0]["close"], 562.0)   # from `p`, NOT `c` (c=change)
        self.assertEqual(candles[0]["high"], 562.0)    # from `h`
        self.assertEqual(candles[0]["volume"], 32)     # from `q`
        self.assertIsInstance(candles[0]["timestamp"], str)  # epoch ms -> ISO
        self.assertEqual(candles[1]["close"], 568.0)

    def test_list_shape(self):
        payload = [[1762401600377, 560.0, 565.0, 558.0, 562.0, 500]]
        candles = cse_api.parse_candles(payload)
        self.assertEqual(candles[0]["open"], 560.0)
        self.assertEqual(candles[0]["close"], 562.0)
        self.assertEqual(candles[0]["volume"], 500)

    def test_standard_dict_shape(self):
        payload = {"chartData": [{"date": "2025-11-07", "open": 1, "high": 2,
                                  "low": 0.5, "close": 1.5, "volume": 42}]}
        candles = cse_api.parse_candles(payload)
        self.assertEqual(candles[0]["close"], 1.5)
        self.assertEqual(candles[0]["timestamp"], "2025-11-07")

    def test_unknown_shape_returns_empty_not_debug(self):
        self.assertEqual(cse_api.parse_candles({"weird": 123}), [])


class TestPeriods(unittest.TestCase):
    def test_1w_is_not_1d_anymore(self):
        # Regression test for the original bug: {"1D": 0, "1W": 0}
        self.assertNotEqual(cse_api.PERIOD_MAP["1W"], cse_api.PERIOD_MAP["1D"])

    def test_invalid_period_rejected(self):
        _data, error = cse_api.get_chart_data("LOLC.N0000", "5X")
        self.assertIn("Invalid period", error)


class TestMarketStatusAndTrades(unittest.TestCase):
    def setUp(self):
        cse_api.clear_caches()

    def test_market_status_parse(self):
        with patch.object(cse_api, "_post", return_value=({"status": "Market Closed"}, None)):
            data, error = cse_api.get_market_status()
        self.assertIsNone(error)
        self.assertFalse(data["is_open"])
        self.assertEqual(data["source"], "cse_lk_direct")

    def test_detailed_trades_cached(self):
        payload = {"reqDetailTrades": [
            {"symbol": "LOLC.N0000", "name": "LOLC", "price": 546.5,
             "change": -2.5, "changePercentage": -0.455, "qty": 1000,
             "trades": 5, "turnover": 1, "volume": 1000},
        ]}
        with patch.object(cse_api, "_post", return_value=(payload, None)) as post:
            gainers, _ = cse_api.get_top_gainers(10)
            losers, _ = cse_api.get_top_losers(10)
            volume, _ = cse_api.get_top_volume(10)
        # All three tools share ONE detailedTrades call thanks to cache
        post.assert_called_once()
        self.assertEqual(gainers[0]["symbol"], "LOLC.N0000")
        self.assertEqual(len(losers), 1)
        self.assertEqual(len(volume), 1)

    def test_http_error_includes_status_code(self):
        mock_resp = MagicMock(status_code=503)
        mock_resp.raise_for_status.side_effect = cse_api.requests.exceptions.HTTPError("boom")
        with patch.object(cse_api.requests, "post", return_value=mock_resp):
            _data, error = cse_api._post("anything")
        self.assertIn("503", error)


if __name__ == "__main__":
    unittest.main()
