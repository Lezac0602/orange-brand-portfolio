import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd

from market_data import COLUMNS, FEED, SYMBOL, recent_day_bars


class FakeClient:
    def __init__(self, frame):
        self.frame = frame

    def get_stock_bars(self, request):
        assert request.symbol_or_symbols == SYMBOL
        assert request.feed == FEED
        return SimpleNamespace(df=self.frame)


class MarketDataTest(unittest.TestCase):
    def test_recent_trading_day_in_new_york_timezone(self):
        timestamps = pd.to_datetime(["2026-09-22T19:59:00Z", "2026-09-23T13:31:00Z"])
        frame = pd.DataFrame({
            "open": [10, 11], "high": [10, 12], "low": [9, 10],
            "close": [9, 12], "volume": [100, 200],
            "trade_count": [2, 3], "vwap": [9.5, 11.5],
        }, index=pd.MultiIndex.from_arrays([[SYMBOL, SYMBOL], timestamps], names=["symbol", "timestamp"]))
        result = recent_day_bars(FakeClient(frame), datetime(2026, 9, 23, 14, tzinfo=timezone.utc))
        self.assertEqual(list(result.columns), COLUMNS)
        self.assertEqual(len(result), 1)
        self.assertEqual(result.iloc[0]["close"], 12)

    def test_no_iex_bars_is_empty(self):
        frame = pd.DataFrame(columns=COLUMNS)
        self.assertTrue(recent_day_bars(FakeClient(frame)).empty)


if __name__ == "__main__":
    unittest.main()
