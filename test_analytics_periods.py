import tempfile
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

from broker_history import get_opening_prices
from portfolio_analytics import analytics_window, calculate_portfolio_analytics, opening_positions_at, value_period_analytics


class AnalyticsPeriodTests(unittest.TestCase):
    def test_year_start_is_independent_of_the_old_july_snapshot(self):
        import server
        now = datetime(2026, 11, 14, 4, tzinfo=timezone.utc)
        for period, expected in (("all", "2026-01-01T05:00:00+00:00"), ("6m", "2026-05-14T04:00:00+00:00"),
                ("1y", "2026-01-01T05:00:00+00:00")):
            result = analytics_window(period, now, server.ANALYTICS_HISTORY_START)
            self.assertEqual(result["period_start"], expected)
            self.assertEqual(result["coverage_limited"], period == "1y")

    def test_calendar_months_and_actual_history_coverage(self):
        now = datetime(2026, 11, 13, 4, tzinfo=timezone.utc)
        baseline = datetime(2026, 7, 19, 16, tzinfo=timezone.utc)
        three = analytics_window("3m", now, baseline)
        self.assertEqual(three["period_start"], "2026-08-13T04:00:00+00:00")
        self.assertFalse(three["coverage_limited"])
        for period, date in (("6m", "2026-05-13"), ("1y", "2025-11-13")):
            result = analytics_window(period, now, baseline)
            self.assertEqual(result["requested_period_start"][:10], date)
            self.assertEqual(result["period_start"], baseline.isoformat())
            self.assertTrue(result["coverage_limited"])
        self.assertEqual(analytics_window("all", now, baseline)["period_start"], baseline.isoformat())
        with self.assertRaises(ValueError):
            analytics_window("2y", now, baseline)

    def test_leap_day_and_month_end_are_clamped_to_a_valid_date(self):
        old = datetime(2020, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(analytics_window("3m", datetime(2024, 5, 31, tzinfo=timezone.utc), old)["period_start"][:10], "2024-02-29")
        self.assertEqual(analytics_window("1y", datetime(2024, 2, 29, tzinfo=timezone.utc), old)["period_start"][:10], "2023-02-28")

    def test_carry_in_cost_and_remove_pre_period_floating_and_realized_gains(self):
        start = datetime(2026, 8, 13, 4, tzinfo=timezone.utc)
        initial = [{"symbol": "TEST", "quantity": "10", "cost_price": "10"}]
        fills = [
            {"symbol": "TEST", "side": "SELL", "filled_quantity": "2", "filled_price": "12", "filled_time_at": "2026-08-01T12:00:00Z"},
            {"symbol": "TEST", "side": "BUY", "filled_quantity": "2", "filled_price": "14", "filled_time_at": "2026-08-02T12:00:00Z"},
            {"symbol": "TEST", "side": "SELL", "filled_quantity": "5", "filled_price": "15", "filled_time_at": start.isoformat()},
        ]
        opening = opening_positions_at(initial, fills, start)
        self.assertEqual(Decimal(opening[0]["cost_price"]), Decimal("10.8"))
        result = calculate_portfolio_analytics(opening,
            [{"symbol": "TEST", "quantity": "5", "cost_price": "10.8", "last_price": "20"}], fills[2:], dividends={"TEST": "2"})
        result = value_period_analytics(result, {"TEST": "12"})
        row = result["rows"][0]
        self.assertEqual(Decimal(row["opening_unrealized_pnl"]), 12)
        self.assertEqual(Decimal(row["realized_pnl"]), 21)
        self.assertEqual(Decimal(row["total_pnl"]), 57)
        self.assertEqual(Decimal(result["total_pnl"]), 57)
        missing = calculate_portfolio_analytics(opening,
            [{"symbol": "TEST", "quantity": "10", "cost_price": "10.8", "last_price": "20"}], [])
        missing = value_period_analytics(missing, {})
        self.assertIsNone(missing["rows"][0]["total_pnl"])
        self.assertIsNone(missing["return_methods"]["simple"]["rate_pct"])

    def test_opening_prices_ignore_future_bars_and_reuse_cached_history(self):
        start = datetime(2026, 8, 13, 4, tzinfo=timezone.utc)
        frame = Mock()
        frame.to_dict.return_value = [{"time_key": "2026-08-12 00:00:00", "close": 12},
                                     {"time_key": "2026-08-13 00:00:00", "close": 99}]
        context = Mock()
        context.request_history_kline.return_value = (0, frame, None)
        with tempfile.TemporaryDirectory() as directory, patch("futu.OpenQuoteContext", return_value=context):
            path = Path(directory) / "prices.json"
            self.assertEqual(get_opening_prices({"TEST"}, start, "127.0.0.1", 11111, path), {"TEST": "12"})
            self.assertEqual(get_opening_prices({"TEST"}, start, "127.0.0.1", 11111, path), {"TEST": "12"})
        context.request_history_kline.assert_called_once()
        context.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
