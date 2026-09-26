import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd

from indicators import daily_indicators
from market_data import NY, daily_sip_bars
from strategies import intraday_signals


class FakeClient:
    def get_stock_bars(self, request):
        self.request = request
        return SimpleNamespace(df=pd.DataFrame())


class DailyTest(unittest.TestCase):
    def test_sip_daily_excludes_unfinished_us_session(self):
        client = FakeClient()
        daily_sip_bars(client, datetime(2026, 9, 24, 14, tzinfo=timezone.utc))
        # alpaca-py normalizes the request datetime to naive UTC.
        self.assertEqual(client.request.end, datetime(2026, 9, 24, 4))

    def test_daily_metrics_have_recovery_and_history(self):
        sessions = pd.bdate_range("2025-09-01", periods=260, tz="America/New_York")
        rows = []
        for i, timestamp in enumerate(sessions):
            for symbol, price in (("SPY", 100 + i * 0.1), ("RKLB", 100 - min(i, 240) * 0.25 + max(i - 240, 0) * 0.5)):
                rows.append({
                    "symbol": symbol, "session": str(timestamp.date()), "timestamp": timestamp,
                    "open": price, "high": price * 1.01, "low": price * 0.99,
                    "close": price, "volume": 1000, "trade_count": 10, "vwap": price,
                })
        sectors, watch = daily_indicators(pd.DataFrame(rows))
        self.assertEqual(sectors.iloc[0]["symbol"], "SPY")
        self.assertEqual(watch.iloc[0]["symbol"], "RKLB")
        self.assertEqual(watch.iloc[0]["watch_score"], min(watch.iloc[0]["depressed_score"], watch.iloc[0]["recovery_score"]))
        self.assertTrue(watch.iloc[0]["ma20_rising"])

    def test_orb_requires_fresh_current_session(self):
        rows = []
        for day in range(17, 24):
            if day in (19, 20):
                continue
            rows.append(self._bar(f"2026-09-{day:02d}T13:35:00Z", 10, 10, 100))
        rows += [self._bar("2026-09-24T13:30:00Z", 10, 10, 100), self._bar("2026-09-24T13:36:00Z", 11, 11, 500)]
        bars = pd.DataFrame(rows)
        live = intraday_signals(bars, {}, {}, datetime(2026, 9, 24, 13, 37, tzinfo=timezone.utc))
        self.assertIn("ORB breakout candidate", live.iloc[0]["signals"])
        self.assertIn("unusual volume candidate", live.iloc[0]["signals"])
        closed = intraday_signals(bars, {}, {}, datetime(2026, 9, 24, 21, tzinfo=timezone.utc))
        self.assertEqual(closed.iloc[0]["signals"], "")

    @staticmethod
    def _bar(timestamp, price, high, volume):
        stamp = pd.Timestamp(timestamp)
        return {
            "symbol": "RKLB", "timestamp": stamp,
            "session": str(stamp.tz_convert(NY).date()),
            "open": price, "high": high, "low": price,
            "close": price, "vwap": price, "volume": volume,
            "trade_count": 1,
        }


if __name__ == "__main__":
    unittest.main()
