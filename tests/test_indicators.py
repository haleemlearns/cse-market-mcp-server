import unittest

from cse_mcp.data import indicators

from conftest import make_candles


class TestSeries(unittest.TestCase):
    def test_sma(self):
        self.assertEqual(indicators.sma(list(range(1, 11)), 5)[-1], 8.0)
        self.assertIsNone(indicators.sma([1, 2], 5)[-1])

    def test_ema_seed_and_step(self):
        # seed = mean(1,2,3)=2 ; k=0.5 -> 4*0.5+2*0.5=3 ; 5*0.5+3*0.5=4
        out = indicators.ema([1, 2, 3, 4, 5], 3)
        self.assertAlmostEqual(out[2], 2.0)
        self.assertAlmostEqual(out[3], 3.0)
        self.assertAlmostEqual(out[4], 4.0)

    def test_rsi_all_gains_is_100_all_losses_is_0(self):
        up = [float(i) for i in range(1, 40)]
        down = [float(40 - i) for i in range(40)]
        self.assertAlmostEqual(indicators.rsi(up)[-1], 100.0)
        self.assertAlmostEqual(indicators.rsi(down)[-1], 0.0)

    def test_rsi_flat_is_50(self):
        self.assertAlmostEqual(indicators.rsi([10.0] * 30)[-1], 50.0)

    def test_macd_flat_is_zero(self):
        line, sig, hist = indicators.macd([10.0] * 60)
        self.assertAlmostEqual(line[-1], 0.0, places=6)
        self.assertAlmostEqual(hist[-1], 0.0, places=6)

    def test_bollinger_middle_is_sma(self):
        closes = [float(i) for i in range(1, 41)]
        upper, middle, lower = indicators.bollinger(closes, 20, 2.0)
        self.assertAlmostEqual(middle[-1], indicators.sma(closes, 20)[-1])
        self.assertGreater(upper[-1], middle[-1])
        self.assertGreater(middle[-1], lower[-1])


class TestComputeIndicators(unittest.TestCase):
    def test_full_shape_and_source(self):
        data, error = indicators.compute_indicators(make_candles(260), "LOLC.N0000", "1d")
        self.assertIsNone(error)
        self.assertEqual(data["source"], "local_calculation")
        self.assertEqual(data["symbol"], "LOLC.N0000")
        self.assertIn(data["summary"]["recommendation"],
                      {"BUY", "SELL", "NEUTRAL", "STRONG_BUY", "STRONG_SELL"})
        self.assertIsNotNone(data["oscillators"]["rsi"])
        self.assertTrue(0 <= data["oscillators"]["rsi"] <= 100)
        self.assertIsNotNone(data["moving_averages"]["ema_50"])
        self.assertIsNotNone(data["moving_averages"]["ema_200"])  # 260 candles
        self.assertIsNotNone(data["bollinger_bands"]["upper"])
        # ADX is a Layer-2-only field locally
        self.assertIsNone(data["oscillators"]["adx"])

    def test_insufficient_history_errors_cleanly(self):
        data, error = indicators.compute_indicators(make_candles(10), "NEW.N0000", "1d")
        self.assertIsNone(data)
        self.assertIn("Not enough candle history", error)

    def test_empty_candles(self):
        data, error = indicators.compute_indicators([], "X.N0000", "1d")
        self.assertIsNone(data)
        self.assertIn("Not enough", error)


class TestResample(unittest.TestCase):
    def test_weekly_aggregation(self):
        candles = make_candles(30)
        weekly = indicators.resample_candles(candles, "1w")
        self.assertLess(len(weekly), len(candles))
        for w in weekly:
            self.assertGreaterEqual(w["high"], w["low"])
            self.assertIsNotNone(w["close"])

    def test_daily_passthrough(self):
        candles = make_candles(5)
        self.assertEqual(indicators.resample_candles(candles, "1d"), candles)


if __name__ == "__main__":
    unittest.main()
