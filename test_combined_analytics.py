import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

from broker_history import futu_dividends, futu_fills, get_webull_dividends, import_webull_dividends
from portfolio_analytics import calculate_portfolio_analytics, merge_portfolio_analytics


def portfolio(broker, cost, dividend, complete=True):
    result = calculate_portfolio_analytics(
        [{"symbol": "TEST", "quantity": "10", "cost_price": str(cost)}],
        [{"symbol": "TEST", "quantity": "6", "cost_price": str(cost), "last_price": "14"}],
        [{"symbol": "TEST", "side": "SELL", "filled_quantity": "4", "filled_price": "15", "filled_time_at": "2026-08-01T12:00:00Z"}],
        "16", {"TEST": dividend}, complete)
    result["broker"] = broker
    return result


class CombinedAnalyticsTests(unittest.TestCase):
    def test_webull_history_recovers_a_rejected_cursor_by_splitting_dates(self):
        import server
        trade = Mock()
        trade.account_v2.client.get_response.side_effect = [
            Mock(json=lambda: {"data": [{"id": "discard-partial"}], "pagination_key": "bad"}),
            server.ServerException("OPENAPI_PARAM_ERR", "The last_client_order_id parameter is invalid", http_status=417),
            Mock(json=lambda: {"data": [{"id": "first"}]}),
            Mock(json=lambda: {"data": [{"id": "second"}]}),
        ]
        with patch.object(server.time, "sleep"):
            result = server.get_order_groups(trade, "account", date(2026, 6, 1), date(2026, 6, 2))
        self.assertEqual(result, [{"id": "first"}, {"id": "second"}])
        self.assertNotIn("pagination_key", trade.account_v2.client.get_response.call_args_list[2].args[0].get_query_params())

    def test_webull_october_history_preserves_closed_trades_and_checks_the_old_snapshot(self):
        import server
        baseline = {"snapshot_at": "2026-07-19T16:00:00+00:00", "positions": [
            {"symbol": "KEEP", "quantity": "2", "cost_price": "10"}]}
        def order(key, symbol, side, qty, price, at):
            return {"order_id": key, "symbol": symbol, "side": side, "filled_quantity": qty,
                "filled_price": price, "filled_time_at": at}
        groups = [{"orders": [order("a", "KEEP", "BUY", 2, 10, "2026-05-22T14:00:00Z"),
            order("b", "CLOSED", "BUY", 1, 20, "2025-10-02T14:00:00Z"),
            order("c", "CLOSED", "SELL", 1, 25, "2025-10-03T14:00:00Z"),
            order("boundary", "KEEP", "BUY", 1, 11, baseline["snapshot_at"])]}]
        with tempfile.TemporaryDirectory() as directory, patch.object(server, "get_webull_stock_events", return_value=[]):
            path = Path(directory) / "orders.json"
            with patch.object(server, "WEBULL_ORDER_HISTORY", path), patch.object(server, "get_order_groups", return_value=groups) as fetch:
                fills = server.get_webull_earlier_fills(None, "account", baseline)
                self.assertEqual(len(fills), 3)
                result = calculate_portfolio_analytics([], baseline["positions"], fills)
                self.assertEqual(Decimal(result["total_realized_pnl"]), 5)
                self.assertEqual(server.get_webull_earlier_fills(None, "account", baseline), fills)
                self.assertEqual(fetch.call_count, 1)
                self.assertEqual(fetch.call_args.args[2], date(2025, 10, 1))
                original = path.read_text(encoding="utf-8")
                fetch.return_value = []
                with self.assertRaisesRegex(RuntimeError, "KEEP"):
                    server.get_webull_earlier_fills(None, "different-account", baseline)
                self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_webull_trade_profit_does_not_require_a_dividend_import(self):
        import server
        fills = [{"order_id": "old-buy", "symbol": "OLD", "side": "BUY", "filled_quantity": "1", "filled_price": "100",
            "filled_time_at": "2025-10-02T14:00:00Z"},
            {"order_id": "old-sell", "symbol": "OLD", "side": "SELL", "filled_quantity": "1", "filled_price": "120",
            "filled_time_at": "2025-10-03T14:00:00Z"}]
        live = {"accounts": [{"account": {"account_id": "test"}}], "positions": [], "webull_cash_usd": "30"}
        with patch.object(server, "get_webull_positions", return_value=live), \
                patch.object(server, "get_trade_client"), patch.object(server, "get_order_groups", return_value=[]), \
                patch.object(server, "get_webull_earlier_fills", return_value=fills), \
                patch.object(server, "get_webull_stock_events", return_value=[]), \
                patch.object(server, "get_webull_scope_cashflows", return_value=([], False)), \
                patch.object(server, "get_webull_cashflow_audit", return_value={"verified": False}), \
                patch("broker_history.get_webull_dividends", side_effect=AssertionError("Paused")):
            result = server.get_webull_analytics({"snapshot_at": "2026-07-19T16:00:00+00:00", "positions": []}, server.ANALYTICS_HISTORY_START)
        self.assertEqual(result["period_start"], "2025-10-01T04:00:00+00:00")
        self.assertEqual(Decimal(result["total_pnl"]), 20)
        self.assertEqual(Decimal(result["total_dividends"]), 0)
        self.assertFalse(result["dividends_included"])
        self.assertEqual(result["filled_orders"], 2)
        futu = portfolio("Futu", 20, "1")
        merged = merge_portfolio_analytics([result, futu])
        self.assertEqual(Decimal(merged["total_dividends"]), 1)
        self.assertEqual(merged["dividends_excluded_brokers"], ["Webull"])
        old = next(row for row in merged["rows"] if row["symbol"] == "OLD")
        self.assertFalse(old["brokers"][0]["dividends_included"])

    def test_webull_history_splits_a_full_page_without_a_cursor_instead_of_truncating(self):
        import server
        trade = Mock()
        trade.account_v2.client.get_response.side_effect = [
            Mock(json=lambda: {"data": [{}] * 100}),
            Mock(json=lambda: {"data": [{"client_order_id": "first"}]}),
            Mock(json=lambda: {"data": [{"client_order_id": "second"}]}),
        ]
        with patch.object(server.time, "sleep"):
            result = server.get_order_groups(trade, "account", date(2026, 7, 19), date(2026, 7, 20))
        self.assertEqual(result, [{"client_order_id": "first"}, {"client_order_id": "second"}])

    def test_webull_history_splits_long_ranges_into_complete_month_windows(self):
        import server
        trade = Mock()
        trade.account_v2.client.get_response.return_value = Mock(json=lambda: {"data": []})
        with patch.object(server.time, "sleep"):
            server.get_order_groups(trade, "account", date(2026, 7, 19), date(2026, 11, 13))
        calls = trade.account_v2.client.get_response.call_args_list
        self.assertEqual(len(calls), 4)
        self.assertEqual(calls[0].args[0].get_query_params()["start_time"], "2026-07-19T00:00:00.000Z")
        self.assertEqual(calls[-1].args[0].get_query_params()["end_time"], "2026-11-13T23:59:59.999Z")

    def test_webull_history_uses_time_parameters_and_reads_all_cursor_pages(self):
        import server
        first = {"client_order_id": "page1", "orders": [{"filled_time_at": "2026-11-20T12:00:00Z"}]}
        second = {"client_order_id": "page2", "orders": [{"filled_time_at": "2026-08-01T12:00:00Z"}]}
        trade = Mock()
        trade.account_v2.client.get_response.side_effect = [Mock(json=lambda: {"data": [first], "pagination_key": "next"}), Mock(json=lambda: {"data": [second]})]
        with patch.object(server.time, "sleep"):
            result = server.get_order_groups(trade, "account", date(2026, 7, 19), date(2026, 8, 5))
        self.assertEqual(result, [first, second])
        request = trade.account_v2.client.get_response.call_args_list[1].args[0]
        self.assertEqual(request.get_query_params()["pagination_key"], "next")
        self.assertEqual(request.get_query_params()["start_time"], "2026-07-19T00:00:00.000Z")

    def test_merges_money_and_recomputes_rates_without_pooling_account_costs(self):
        result = merge_portfolio_analytics([portfolio("Webull", 10, "4"), portfolio("Futu", 20, "1")])
        row = result["rows"][0]
        self.assertEqual(len(result["rows"]), 1)
        self.assertEqual(Decimal(row["position_cost"]), 15)
        self.assertEqual(Decimal(row["quantity"]), 12)
        self.assertEqual(Decimal(row["realized_pnl"]), 0)
        self.assertEqual(Decimal(row["unrealized_pnl"]), -12)
        self.assertEqual(Decimal(row["dividends"]), 5)
        self.assertEqual(Decimal(row["total_pnl"]), -7)
        self.assertEqual(Decimal(result["total_funds"]), 200)
        self.assertEqual(Decimal(row["fund_weight_pct"]), 84)
        self.assertAlmostEqual(float(row["dividend_pct"]), 5 / 300 * 100)
        self.assertEqual(len(row["brokers"]), 2)

    def test_missing_dividends_remain_unknown_and_known_broker_is_visible(self):
        result = merge_portfolio_analytics([portfolio("Webull", 10, "0", False), portfolio("Futu", 20, "1")])
        row = result["rows"][0]
        self.assertIsNone(row["dividends"])
        self.assertIsNone(row["total_pnl"])
        self.assertIsNone(result["total_dividends"])
        self.assertIsNone(result["return_methods"]["simple"]["rate_pct"])
        self.assertEqual(row["brokers"][1]["dividends"], "1")
        self.assertEqual(Decimal(result["total_realized_pnl"]), 0)

    def test_closed_and_dividend_only_stocks_are_kept(self):
        result = calculate_portfolio_analytics([], [], [], dividends={"OLD": "2.50"})
        row = result["rows"][0]
        self.assertEqual(row["symbol"], "OLD")
        self.assertEqual(Decimal(row["total_pnl"]), Decimal("2.50"))
        self.assertIsNone(row["dividend_pct"])

    def test_duplicate_positions_are_weighted_and_unmatched_sales_are_unknown(self):
        positions = [{"symbol": "TEST", "quantity": "1", "cost_price": "10", "last_price": "20"},
                     {"symbol": "TEST", "quantity": "3", "cost_price": "14", "last_price": "20"}]
        result = calculate_portfolio_analytics(positions, positions, [])
        self.assertEqual(Decimal(result["rows"][0]["position_cost"]), 13)
        self.assertEqual(Decimal(result["total_unrealized_pnl"]), 28)
        result = calculate_portfolio_analytics([], [], [{"symbol": "MISSING", "side": "SELL", "filled_quantity": "1", "filled_price": "100"}])
        self.assertIsNone(result["rows"][0]["realized_pnl"])

    def test_futu_dividends_deduct_tax_ignore_interest_and_deduplicate(self):
        records = [{"cashflow_id": 1, "currency": "USD", "cashflow_type": "现金分红", "cashflow_amount": "0.51", "cashflow_remark": "S&P 500 ETF(SPY) dividend"},
                   {"cashflow_id": 2, "currency": "USD", "cashflow_type": "税", "cashflow_amount": "-0.15", "cashflow_remark": "NRA withholding tax - (SPY) dividend"},
                   {"cashflow_id": 3, "currency": "USD", "cashflow_type": "Interest", "cashflow_amount": "10", "cashflow_remark": "interest"},
                   {"cashflow_id": 4, "currency": "HKD", "cashflow_type": "现金分红", "cashflow_amount": "20", "cashflow_remark": "(SPY) dividend"}]
        amounts, complete, warnings = futu_dividends(records + records[:1], {"SPY"}, date(2026, 11, 13))
        self.assertEqual(amounts, {"SPY": Decimal("0.36")})
        self.assertTrue(complete)
        self.assertFalse(warnings)
        _, complete, warnings = futu_dividends([{"currency": "USD", "cashflow_remark": "unidentified dividend"}], set(), date(2026, 11, 13))
        self.assertFalse(complete)
        self.assertTrue(warnings)

    def test_futu_fill_times_use_market_timezone_and_include_options_but_exclude_hk(self):
        stock = {"deal_id": 1, "code": "US.SPY", "trd_side": "BUY", "qty": 1, "price": 100, "create_time": "2026-07-19 12:30:00"}
        fills = futu_fills([stock, stock, {**stock, "deal_id": 2, "code": "US.SPY261218C500000"},
                            {**stock, "deal_id": 3, "code": "HK.00823"}])
        self.assertEqual(len(fills), 2)
        self.assertEqual(fills[0]["filled_time_at"], "2026-07-19T16:30:00+00:00")
        self.assertEqual(fills[1]["symbol"], "SPY261218C00500000")
        self.assertEqual(fills[1]["multiplier"], "100")

    def test_csv_import_replaces_records_and_invalid_import_preserves_prior_data(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "dividends.json"
            csv = "date,symbol,amount,currency\n2026-10-30,SPY,0.51,USD\n2026-10-30,SPY,-0.15,USD\n"
            for _ in range(2):
                import_webull_dividends(csv, "2026-07-19", "2026-11-13", path)
            original = path.read_text(encoding="utf-8")
            self.assertEqual(len(json.loads(original)["records"]), 2)
            for bad in (csv.replace("USD", "HKD"), csv.replace("0.51", "NaN"), csv.replace("2026-10-30", "2026-01-01")):
                with self.assertRaises(ValueError):
                    import_webull_dividends(bad, "2026-07-19", "2026-11-13", path)
                self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_verified_webull_cashflow_includes_tax_and_collection_fees_by_period(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "dividends.json"
            csv = "date,symbol,amount,currency\n2026-07-31,TEST,2.00,USD\n2026-09-30,TEST,1.00,USD\n2026-09-30,TEST,-0.30,USD\n2026-09-30,TEST,-0.01,USD\n"
            import_webull_dividends(csv, "2026-07-19", "2026-11-13", path)
            saved = json.loads(path.read_text(encoding="utf-8"))
            saved["source"] = "desktop_cashflow"
            path.write_text(json.dumps(saved), encoding="utf-8")
            end = datetime(2026, 11, 13, tzinfo=timezone.utc)
            amounts, complete, warnings = get_webull_dividends(datetime(2026, 7, 19, tzinfo=timezone.utc), end, path)
            self.assertEqual(amounts["TEST"], Decimal("2.69"))
            self.assertTrue(complete)
            self.assertIn("资金流水", warnings[0])
            amounts, complete, _ = get_webull_dividends(datetime(2026, 8, 13, tzinfo=timezone.utc), end, path)
            self.assertEqual(amounts["TEST"], Decimal("0.69"))
            self.assertTrue(complete)
            _, complete, _ = get_webull_dividends(datetime(2026, 8, 13, tzinfo=timezone.utc), datetime(2026, 11, 14, tzinfo=timezone.utc), path)
            self.assertFalse(complete)


if __name__ == "__main__":
    unittest.main()
