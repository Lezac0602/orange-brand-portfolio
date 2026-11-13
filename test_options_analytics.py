import unittest
import json
import tempfile
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

from broker_history import US_TIME, futu_fills, get_futu_history, get_opening_prices
from portfolio_analytics import (calculate_portfolio_analytics, futu_instrument, futu_quote_code,
    merge_portfolio_analytics, opening_positions_at, option_contract, value_period_analytics)
from server import normalize_positions, webull_option


CONTRACT = option_contract("RKLB", "2027-06-17", "60", "PUT", "100")


def fill(side, quantity, price, day=1):
    return {**CONTRACT, "side": side, "filled_quantity": str(quantity), "filled_price": str(price),
        "filled_time_at": f"2026-08-{day:02d}T14:00:00Z"}


class OptionsAnalyticsTests(unittest.TestCase):
    def test_webull_and_futu_identify_the_same_contract_without_merging_stock(self):
        raw = {"symbol": "RKLB", "instrument_type": "OPTION", "option_strategy": "SINGLE", "legs": [{
            "symbol": "RKLB", "option_type": "PUT", "option_expire_date": "2027-06-17",
            "option_exercise_price": "60.0000", "option_contract_multiplier": "100.0000"}]}
        metadata = webull_option(raw)
        self.assertEqual(metadata["symbol"], futu_instrument("US.RKLB270617P60000")["symbol"])
        self.assertEqual(futu_quote_code(metadata["symbol"]), "US.RKLB270617P60000")
        self.assertNotEqual(metadata["symbol"], option_contract("RKLB", "2027-06-17", 60, "CALL", 100)["symbol"])
        self.assertNotEqual(metadata["symbol"], option_contract("RKLB", "2027-06-18", 60, "PUT", 100)["symbol"])
        self.assertNotEqual(metadata["symbol"], option_contract("RKLB", "2027-06-17", 61, "PUT", 100)["symbol"])
        positions = normalize_positions([{"positions": [{**raw, "quantity": "-1", "last_price": "11.43", "cost_price": "13.10", "unrealized_profit_loss": "167.41"}]}], include_options=True)
        self.assertEqual(Decimal(positions[0]["market_value"]), -1143)
        webull = calculate_portfolio_analytics([], positions, [fill("SELL", 1, "13.10")], dividends_complete=False)
        webull["broker"] = "Webull"
        futu = calculate_portfolio_analytics([], [], [fill("SELL_SHORT", 1, 12), fill("BUY_BACK", 1, 10, 2)])
        futu["broker"] = "Futu"
        stock = calculate_portfolio_analytics([], [{"symbol": "RKLB", "quantity": 1, "cost_price": 30, "last_price": 35}],
            [{"symbol": "RKLB", "side": "BUY", "filled_quantity": 1, "filled_price": 30}])
        result = merge_portfolio_analytics([webull, futu, stock])
        self.assertEqual(len(result["rows"]), 2)
        row = next(row for row in result["rows"] if row["symbol"] == CONTRACT["symbol"])
        self.assertTrue(row["reconciled"])
        self.assertEqual(Decimal(row["position_cost"]), Decimal("13.10"))
        self.assertEqual(Decimal(row["last_price"]), Decimal("11.43"))
        self.assertEqual(Decimal(row["total_pnl"]), Decimal("367.41"))
        self.assertEqual(Decimal(row["dividends"]), 0)
        self.assertIsNone(result["total_dividends"])
        self.assertEqual(Decimal(result["option_summary"]["realized_pnl"]), 200)
        self.assertEqual(Decimal(result["option_summary"]["unrealized_pnl"]), Decimal("167.41"))
        self.assertEqual(Decimal(result["option_summary"]["total_pnl"]), Decimal("367.41"))
        self.assertEqual(Decimal(result["option_summary"]["by_broker"]["Futu"]["realized_pnl"]), 200)
        self.assertEqual(result["option_summary"]["contracts"], 1)

    def test_short_partial_covers_and_reopening_use_premium_times_multiplier(self):
        fills = [fill("SELL_SHORT", 2, 12), fill("BUY_BACK", 1, 10, 2),
            fill("SELL_SHORT", 1, 14, 3), fill("BUY_BACK", 2, 11, 4)]
        row = calculate_portfolio_analytics([], [], fills)["rows"][0]
        self.assertTrue(row["reconciled"])
        self.assertEqual(Decimal(row["realized_pnl"]), 600)
        self.assertEqual(Decimal(row["invested_value"]), 3800)
        self.assertEqual(Decimal(row["historical_cost"]), Decimal(38) / 3)

    def test_long_option_sale_and_reversal_keep_direction(self):
        fills = [fill("BUY", 2, 5), fill("SELL", 3, 6, 2), fill("BUY", 1, 4, 3)]
        row = calculate_portfolio_analytics([], [], fills)["rows"][0]
        self.assertTrue(row["reconciled"])
        self.assertEqual(Decimal(row["realized_pnl"]), 400)
        self.assertEqual(Decimal(row["invested_value"]), 1600)

    def test_short_opening_period_value_excludes_preperiod_gain(self):
        fills = [fill("SELL_SHORT", 2, 12), fill("BUY_BACK", 1, 9, 3)]
        start = datetime(2026, 8, 2, tzinfo=timezone.utc)
        opening = opening_positions_at([], fills, start)
        self.assertEqual(Decimal(opening[0]["quantity"]), -2)
        self.assertEqual(Decimal(opening[0]["cost_price"]), 12)
        current = [{**CONTRACT, "quantity": -1, "cost_price": 12, "last_price": 8}]
        result = value_period_analytics(calculate_portfolio_analytics(opening, current, fills[1:]), {CONTRACT["symbol"]: 10})
        row = result["rows"][0]
        self.assertEqual(Decimal(row["opening_unrealized_pnl"]), 400)
        self.assertEqual(Decimal(row["unrealized_pnl"]), 400)
        self.assertEqual(Decimal(row["realized_pnl"]), 300)
        self.assertEqual(Decimal(row["total_pnl"]), 300)
        self.assertGreater(Decimal(row["unrealized_pnl_pct"]), 0)
        result["broker"] = "Futu"
        summary = merge_portfolio_analytics([result])["option_summary"]
        self.assertEqual(Decimal(summary["total_pnl"]), 300)
        self.assertEqual(Decimal(summary["realized_pnl"]), 300)
        self.assertEqual(Decimal(summary["unrealized_pnl"]), 400)

    def test_option_subtotal_remains_visible_when_stock_history_is_incomplete(self):
        options = calculate_portfolio_analytics([], [], [fill("SELL_SHORT", 2, 12), fill("BUY_BACK", 2, 10, 2)])
        options["broker"] = "Futu"
        stocks = calculate_portfolio_analytics([], [], [{"symbol": "MISSING", "side": "SELL", "filled_quantity": 1, "filled_price": 100}])
        stocks["broker"] = "Webull"
        result = merge_portfolio_analytics([options, stocks])
        self.assertIsNone(result["total_pnl"])
        self.assertEqual(Decimal(result["option_summary"]["realized_pnl"]), 400)
        self.assertEqual(Decimal(result["option_summary"]["total_pnl"]), 400)
        incomplete = calculate_portfolio_analytics([], [], [fill("BUY_BACK", 1, 10)])
        incomplete["broker"] = "Webull"
        summary = merge_portfolio_analytics([options, incomplete])["option_summary"]
        self.assertIsNone(summary["realized_pnl"])
        self.assertIsNone(summary["total_pnl"])
        self.assertEqual(Decimal(summary["by_broker"]["Futu"]["realized_pnl"]), 400)
        self.assertIsNone(summary["by_broker"]["Webull"]["realized_pnl"])

    def test_missing_cover_history_stays_unknown_and_adjusted_contracts_require_details(self):
        row = calculate_portfolio_analytics([], [], [fill("BUY_BACK", 1, 10)])["rows"][0]
        self.assertFalse(row["reconciled"])
        self.assertIsNone(row["total_pnl"])
        with self.assertRaisesRegex(ValueError, "交割物"):
            futu_instrument("US.RKLB1270617P60000")
        with self.assertRaises(ValueError):
            option_contract("RKLB", "2027-06-17", 60, "PUT", None)

    def test_futu_short_sides_and_contract_metadata_are_preserved(self):
        records = [{"deal_id": 1, "code": "US.RKLB270617P60000", "trd_side": "SELL_SHORT", "qty": 1,
            "price": 12, "create_time": "2026-08-01 10:00:00"}]
        fills = futu_fills(records + [{**records[0], "deal_id": 2, "trd_side": "BUY_BACK", "price": 10}])
        row = calculate_portfolio_analytics([], [], fills)["rows"][0]
        self.assertEqual(Decimal(row["realized_pnl"]), 200)
        self.assertTrue(row["reconciled"])

    def test_existing_stock_only_baseline_is_rebuilt_with_short_option_carry_in(self):
        day = datetime.now(timezone.utc).date()
        start = datetime.combine(day, datetime.min.time(), tzinfo=US_TIME)
        row = {"code": "US.RKLB270617P60000", "qty": 1, "status": "OK"}
        close = {**row, "deal_id": 2, "trd_side": "BUY_BACK", "price": 10, "create_time": f"{day} 10:00:00"}
        opened = {**row, "deal_id": 1, "trd_side": "SELL_SHORT", "price": 12, "create_time": f"{day - timedelta(days=1)} 10:00:00"}
        context = Mock()
        frame_close, frame_open = Mock(), Mock()
        frame_close.to_dict.return_value, frame_open.to_dict.return_value = [close], [opened]
        context.history_deal_list_query.side_effect = [(0, frame_close), (0, frame_open)]
        with tempfile.TemporaryDirectory() as directory, patch("broker_history.time.sleep"):
            path = Path(directory) / "history.json"
            path.write_text(json.dumps({"1": {"baseline": {"start": start.isoformat(), "positions": []},
                "cash_days": {day.isoformat(): {"fetched_at": time.time(), "records": []}}}}))
            opening, fills, dividends, complete, _ = get_futu_history(context, 1, "REAL", "US", start, [], path)
            self.assertEqual(Decimal(opening[0]["quantity"]), -1)
            self.assertEqual(Decimal(opening[0]["cost_price"]), 12)
            self.assertEqual(json.loads(path.read_text())["1"]["baseline"]["scope"], "stocks-options-v1")
            context.get_acc_cash_flow.assert_not_called()
            result = calculate_portfolio_analytics(opening, [], fills, dividends=dividends, dividends_complete=complete)
            self.assertEqual(Decimal(result["total_realized_pnl"]), 200)

    def test_option_opening_quote_uses_futu_contract_code_and_prior_trading_day(self):
        context, frame = Mock(), Mock()
        frame.to_dict.return_value = [{"time_key": "2026-08-12 00:00:00", "close": 10},
            {"time_key": "2026-08-13 00:00:00", "close": 999}]
        context.request_history_kline.return_value = (0, frame, None)
        with tempfile.TemporaryDirectory() as directory, patch("futu.OpenQuoteContext", return_value=context):
            prices = get_opening_prices({CONTRACT["symbol"]}, datetime(2026, 8, 13, 4, tzinfo=timezone.utc),
                "127.0.0.1", 11111, Path(directory) / "prices.json")
        self.assertEqual(prices[CONTRACT["symbol"]], "10")
        self.assertEqual(context.request_history_kline.call_args.args[0], "US.RKLB270617P60000")


if __name__ == "__main__":
    unittest.main()
