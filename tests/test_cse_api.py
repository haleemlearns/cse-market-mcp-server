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


class TestLiveMarketSummary(unittest.TestCase):
    """Fixtures are the exact live payloads verified 28 Dec 2026."""

    LIVE_ASPI = {"id": 37476769, "value": 20678.81, "lowValue": 20678.66,
                 "highValue": 20825.59, "change": -112.14,
                 "percentage": -0.5393692928894543, "sectorId": 1.0,
                 "timestamp": 1798450020279}
    LIVE_SNP = {"id": 37476766, "value": 5965.46, "lowValue": 5962.59,
                "highValue": 6020.5, "change": -33.97,
                "percentage": -0.57, "sectorId": 40.0,
                "timestamp": 1798448418871}
    LIVE_MKT = {"id": 37472037, "tradeVolume": 2.0584464792E9,
                "shareVolume": 60825620, "tradeDate": 1798450020279,
                "trades": 15771}

    def setUp(self):
        cse_api.clear_caches()

    def test_live_combined_matches_intraday_feed(self):
        with patch.object(
            cse_api, "_post",
            side_effect=[(self.LIVE_ASPI, None), (self.LIVE_SNP, None), (self.LIVE_MKT, None)],
        ) as post:
            data, error = cse_api.get_live_market_summary()
        self.assertIsNone(error)
        self.assertEqual([c.args[0] for c in post.call_args_list],
                         ["aspiData", "snpData", "marketSummery"])
        self.assertEqual(data["aspi"]["value"], 20678.81)
        self.assertEqual(data["aspi"]["change_pct"], -0.5393692928894543)
        self.assertEqual(data["sp_sl20"]["value"], 5965.46)
        self.assertEqual(data["market"]["trades"], 15771)
        self.assertEqual(data["market"]["share_volume"], 60825620)
        # each endpoint keeps its own as-of timestamp (they can differ)
        self.assertEqual(data["aspi"]["as_of_epoch_ms"], 1798450020279)
        self.assertEqual(data["sp_sl20"]["as_of_epoch_ms"], 1798448418871)
        self.assertTrue(data["aspi"]["as_of_sri_lanka"].startswith("2026-12-28"))
        # cached: second call makes no new HTTP calls
        with patch.object(cse_api, "_post", side_effect=AssertionError("must be cached")):
            again, err2 = cse_api.get_live_market_summary()
        self.assertIsNone(err2)
        self.assertEqual(again["aspi"]["value"], 20678.81)

    def test_live_partial_failure_still_returns_what_worked(self):
        with patch.object(
            cse_api, "_post",
            side_effect=[(None, "timeout"), (self.LIVE_SNP, None), (self.LIVE_MKT, None)],
        ):
            data, error = cse_api.get_live_market_summary()
        self.assertIsNone(error)
        self.assertIn("aspi", data["errors"])
        self.assertEqual(data["sp_sl20"]["value"], 5965.46)

    def test_daily_summary_now_labels_freshness_and_date(self):
        # dailyMarketSummery fixture: tradeDate 1798050600000 = 24 Dec 2026 SL
        payload = [[{"tradeDate": 1798050600000, "asi": 20790.95, "spp": 5999.43,
                     "marketTurnover": 1.33e9, "tradesNo": 13407,
                     "volumeOfTurnOverNumber": 50700000, "per": 9.2}]]
        with patch.object(cse_api, "_post", return_value=(payload, None)):
            data, error = cse_api.get_market_summary()
        self.assertIsNone(error)
        row = data[0]
        self.assertEqual(row["summary_type"], "daily_completed_session")
        self.assertIn("PREVIOUS trading day", row["freshness_note"])
        self.assertTrue(row["trade_date_sri_lanka"].startswith("2026-12-24"))


class TestCommunityDocumentedEndpoints(unittest.TestCase):
    """Fixtures follow GH0STH4CKER docs samples (index.html).

    Those samples are sparse ({"symbol": ..., "price": ..., ...}), so
    parsers must normalise known aliases AND preserve unknown fields
    instead of dropping live CSE data.
    """

    def setUp(self):
        cse_api.clear_caches()

    def test_today_share_prices_filter_cache_and_extra_fields(self):
        payload = [
            {"symbol": "ABAN.N0000", "lastTradedPrice": 579.75, "change": 29.0,
             "changePercentage": 5.21, "brandNewFieldFromCse": "keep-me"},
            {"symbol": "LOLC.N0000", "lastTradedPrice": 546.5, "change": -2.5,
             "changePercentage": -0.455},
        ]
        with patch.object(cse_api, "_post", return_value=(payload, None)) as post:
            all_data, error = cse_api.get_today_share_prices()
            filtered, err2 = cse_api.get_today_share_prices(["lolc"])
        self.assertIsNone(error)
        self.assertIsNone(err2)
        post.assert_called_once_with("todaySharePrice")  # second call cached
        self.assertEqual(all_data["endpoint"], "todaySharePrice")
        self.assertEqual(all_data["count"], 2)
        self.assertEqual(all_data["rows"][0]["price"], 579.75)
        self.assertEqual(all_data["rows"][0]["extra"]["brandNewFieldFromCse"], "keep-me")
        # base-symbol filter: "lolc" matches LOLC.N0000
        self.assertEqual(filtered["count"], 1)
        self.assertEqual(filtered["rows"][0]["symbol"], "LOLC.N0000")
        self.assertEqual(filtered["requested_symbols"], ["LOLC"])

    def test_trade_summary_reqTradeSummery_wrapper(self):
        payload = {"reqTradeSummery": [
            {"symbol": "ABAN.N0000", "price": 579.75, "qty": 123,
             "turnover": 71309.25, "someLiveField": 7},
        ]}
        with patch.object(cse_api, "_post", return_value=(payload, None)) as post:
            data, error = cse_api.get_trade_summary(["ABAN.N0000"])
        self.assertIsNone(error)
        post.assert_called_once_with("tradeSummary")
        row = data["rows"][0]
        self.assertEqual(row["price"], 579.75)
        self.assertEqual(row["volume"], 123)
        self.assertEqual(row["turnover"], 71309.25)
        self.assertEqual(row["extra"]["someLiveField"], 7)

    def test_financial_announcements_typo_key_and_symbol_filter(self):
        # CSE/docs spelling is "reqFinancialAnnouncemnets" (sic).
        payload = {"reqFinancialAnnouncemnets": [
            {"symbol": "LDEV", "company": "LANKEM DEVELOPMENTS PLC",
             "fileText": "Annual Report 2024/2025",
             "announcementDate": 1797378600000,
             "filePath": "uploads/example.pdf", "newCseField": "preserved"},
            {"symbol": "LOLC", "company": "L O L C HOLDINGS PLC",
             "fileText": "Interim Financial Statements", "date": "2026-12-20"},
        ]}
        with patch.object(cse_api, "_post", return_value=(payload, None)) as post:
            data, error = cse_api.get_announcements("financial", 10, "LDEV.N0000")
        self.assertIsNone(error)
        post.assert_called_once_with("getFinancialAnnouncement")
        self.assertEqual(data["category"], "financial")
        self.assertEqual(data["count"], 1)
        ann = data["announcements"][0]
        self.assertEqual(ann["title"], "Annual Report 2024/2025")
        self.assertEqual(ann["company"], "LANKEM DEVELOPMENTS PLC")
        self.assertEqual(ann["url"], "uploads/example.pdf")
        self.assertEqual(ann["extra"]["newCseField"], "preserved")
        self.assertTrue(str(ann["date_sri_lanka"]).startswith("2026-12"))

    def test_approved_announcements_generic_wrapper_and_invalid_category(self):
        payload = {"approvedAnnouncements": [
            {"company": "LANKEM DEVELOPMENTS PLC", "fileText": "Approved announcement"},
        ]}
        with patch.object(cse_api, "_post", return_value=(payload, None)) as post:
            data, error = cse_api.get_announcements("approved", limit=5)
        self.assertIsNone(error)
        post.assert_called_once_with("approvedAnnouncement")
        self.assertEqual(data["announcements"][0]["company"], "LANKEM DEVELOPMENTS PLC")

        _data, error = cse_api.get_announcements("not_a_category")
        self.assertIn("Invalid announcement category", error)
        self.assertIn("financial", error)


if __name__ == "__main__":
    unittest.main()
