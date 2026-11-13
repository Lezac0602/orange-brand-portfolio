import tempfile
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

from broker_history import audit_futu_cashflows, get_split_events
from portfolio_analytics import calculate_portfolio_analytics, merge_portfolio_analytics, opening_positions_at, value_period_analytics


def trade(side, quantity, price, day=1):
    return {"symbol": "TEST", "side": side, "filled_quantity": str(quantity), "filled_price": str(price),
        "filled_time_at": f"2026-08-{day:02d}T14:00:00Z"}


class ReturnMethodTests(unittest.TestCase):
    def test_explicit_stock_short_and_buy_cover_include_realized_profit(self):
        result = calculate_portfolio_analytics([], [], [trade("SHORT", 1, "120.38"), trade("BUY", 1, "110.11", 2)])
        self.assertEqual(Decimal(result["total_realized_pnl"]), Decimal("10.27"))
        self.assertIsNotNone(result["return_methods"]["simple"]["rate_pct"])
        self.assertEqual(Decimal(result["invested_value"]), Decimal("120.38"))

    def test_long_sale_then_short_and_cover_do_not_count_cover_as_new_capital(self):
        fills = [trade("SELL", 1, 120), trade("SELL_SHORT", 2, 130, 2), trade("BUY", 1, 110, 3)]
        result = calculate_portfolio_analytics([{"symbol": "TEST", "quantity": 1, "cost_price": 100}],
            [{"symbol": "TEST", "quantity": -1, "cost_price": 130, "last_price": 125}], fills)
        self.assertTrue(result["rows"][0]["reconciled"])
        self.assertEqual(Decimal(result["total_realized_pnl"]), 40)
        self.assertEqual(Decimal(result["total_unrealized_pnl"]), 5)
        self.assertEqual(Decimal(result["invested_value"]), 360)
        missing = calculate_portfolio_analytics([], [], [trade("SELL", 1, 100)])
        self.assertIsNone(missing["total_pnl"], "An unexplained stock sale must not become an invented short")

    def test_reverse_split_changes_units_but_not_total_cost_or_profit(self):
        split = {"symbol": "TEST", "side": "SPLIT", "share_factor": ".25", "filled_time_at": "2026-08-02T04:00:00Z"}
        fills = [trade("BUY", 8, 5), split, trade("SELL", 1, 25, 3)]
        result = calculate_portfolio_analytics([], [{"symbol": "TEST", "quantity": 1, "cost_price": 20, "last_price": 24}], fills)
        self.assertTrue(result["rows"][0]["reconciled"])
        self.assertEqual(Decimal(result["total_realized_pnl"]), 5)
        self.assertEqual(Decimal(result["total_pnl"]), 9)
        self.assertEqual(Decimal(result["invested_value"]), 40)
        opening = opening_positions_at([], fills, datetime(2026, 8, 3, tzinfo=timezone.utc))
        self.assertEqual(Decimal(opening[0]["quantity"]), 2)
        self.assertEqual(Decimal(opening[0]["cost_price"]), 20)

    def test_split_api_uses_old_to_new_ratio_and_caches_actions(self):
        frame, context = Mock(), Mock()
        frame.to_dict.return_value = [{"ex_div_date": "2026-08-02", "split_ratio": 4},
            {"ex_div_date": "2026-08-03", "split_ratio": float("nan")}]
        context.get_rehab.return_value = (0, frame)
        start, end = datetime(2026, 8, 1, tzinfo=timezone.utc), datetime(2026, 8, 4, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory, patch("futu.OpenQuoteContext", return_value=context):
            path = Path(directory) / "actions.json"
            events = get_split_events({"TEST"}, start, end, "127.0.0.1", 11111, path)
            self.assertEqual(events[0]["share_factor"], "0.25")
            self.assertEqual(events[0]["filled_time_at"], "2026-08-02T04:00:00+00:00")
            self.assertEqual(get_split_events({"TEST"}, start, end, "127.0.0.1", 11111, path), events)
        context.get_rehab.assert_called_once()

    def test_cashflow_audit_matches_trade_settlements_and_dividends(self):
        start = datetime(2026, 8, 1, 4, tzinfo=timezone.utc)
        fills = [trade("SELL", 1, "100.005")]
        rows = [{"cashflow_id": 1, "currency": "USD", "clearing_date": "2026-08-01", "cashflow_type": "其他", "cashflow_amount": "100.01", "cashflow_remark": ""},
            {"cashflow_id": 2, "currency": "USD", "clearing_date": "2026-08-01", "cashflow_type": "现金分红", "cashflow_amount": "2", "cashflow_remark": "TEST dividend"}]
        audit = audit_futu_cashflows(rows + rows[:1], fills, start)
        self.assertTrue(audit["verified"])
        self.assertEqual(Decimal(audit["net_cash_change"]), Decimal("102.01"))
        self.assertFalse(audit_futu_cashflows(rows[:1], [], start)["verified"])
        self.assertFalse(audit_futu_cashflows([], fills, start)["verified"])
        self.assertFalse(audit_futu_cashflows(rows + [{**rows[0], "cashflow_id": 3, "cashflow_type": "存入资金"}], fills, start)["verified"])
        self.assertFalse(audit_futu_cashflows(rows, fills, datetime(2026, 8, 1, 14, tzinfo=timezone.utc))["verified"])

    def test_both_returns_use_us_net_assets_when_there_are_no_external_flows(self):
        result = calculate_portfolio_analytics([{"symbol": "TEST", "quantity": 10, "cost_price": 10}],
            [{"symbol": "TEST", "quantity": 5, "cost_price": 10, "last_price": 20}],
            [trade("SELL", 5, 15)], 177, {"TEST": 2})
        result.update(broker="Futu", cashflow_audit={"verified": True, "external_flow_count": 0, "net_cash_change": "77", "reason": "无外部现金流"})
        result = value_period_analytics(result, {"TEST": 12})
        self.assertEqual(Decimal(result["opening_funds"]), 220)
        for method in ("money_weighted", "time_weighted"):
            self.assertAlmostEqual(float(result["return_methods"][method]["rate_pct"]), 57 / 220 * 100)
        webull = calculate_portfolio_analytics([], [], [])
        webull["broker"] = "Webull"
        merged = merge_portfolio_analytics([webull, result])
        self.assertIsNone(merged["return_methods"]["money_weighted"]["rate_pct"])
        self.assertIsNotNone(merged["broker_return_methods"]["Futu"]["money_weighted"]["rate_pct"])

    def test_missing_opening_quotes_or_unknown_cashflows_do_not_produce_rates(self):
        result = calculate_portfolio_analytics([{"symbol": "TEST", "quantity": 1, "cost_price": 10}],
            [{"symbol": "TEST", "quantity": 1, "cost_price": 10, "last_price": 12}], [], 100)
        result["cashflow_audit"] = {"verified": True, "external_flow_count": 0, "net_cash_change": "0", "reason": "无外部现金流"}
        self.assertIsNone(value_period_analytics(result, {})["return_methods"]["time_weighted"]["rate_pct"])
        result["cashflow_audit"] = {"verified": False, "reason": "存在未知入金"}
        self.assertIsNone(value_period_analytics(result, {"TEST": 10})["return_methods"]["money_weighted"]["rate_pct"])

    def test_partial_simple_return_excludes_unknown_symbol_and_its_cost(self):
        result = calculate_portfolio_analytics([{"symbol": "TEST", "quantity": 10, "cost_price": 10}],
            [{"symbol": "TEST", "quantity": 10, "cost_price": 10, "last_price": 12},
                {"symbol": "UNKNOWN", "quantity": 2, "cost_price": 50, "last_price": 60}], [])
        simple = result["return_methods"]["simple"]
        self.assertIsNone(simple["rate_pct"])
        self.assertEqual(Decimal(simple["verified_rate_pct"]), 20)
        self.assertEqual(Decimal(simple["verified_cost"]), 100)
        self.assertEqual(simple["excluded_symbols"], ["UNKNOWN"])

    def test_usd_cash_excludes_hkd_equivalent_in_deprecated_total_cash(self):
        import pandas as pd
        import server
        context = Mock()
        context.get_acc_list.return_value = (0, pd.DataFrame([{"acc_id": 1, "trd_env": "REAL"}]))
        context.position_list_query.return_value = (0, pd.DataFrame())
        context.accinfo_query.return_value = (0, pd.DataFrame([{"cash": 500.28, "us_cash": 419.62}]))
        with patch("futu.OpenSecTradeContext", return_value=context), patch.object(server.socket, "create_connection"), \
                patch.object(server, "get_futu_setting", side_effect=lambda env, key, default: default):
            _, cash, _ = server.get_futu_portfolio_live()
        self.assertEqual(Decimal(cash), Decimal("419.62"))
        context.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
