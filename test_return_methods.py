import tempfile
import json
import configparser
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

from broker_history import audit_futu_cashflows, get_split_events, get_webull_cashflow_audit, get_webull_scope_cashflows, get_webull_stock_events
from portfolio_analytics import aggregate_return_methods, calculate_portfolio_analytics, exclude_analytics_symbols, merge_portfolio_analytics, modified_dietz_return, money_weighted_return, monthly_contribution_flows, opening_positions_at, value_period_analytics


def trade(side, quantity, price, day=1):
    return {"symbol": "TEST", "side": side, "filled_quantity": str(quantity), "filled_price": str(price),
        "filled_time_at": f"2026-08-{day:02d}T14:00:00Z"}


class ReturnMethodTests(unittest.TestCase):
    def test_user_excluded_stock_removes_profit_cost_dividends_and_preserves_account_weights(self):
        opening = [{"symbol": "SKIP", "quantity": 1, "cost_price": 100},
            {"symbol": "KEEP", "quantity": 1, "cost_price": 100}]
        current = [{**row, "last_price": 110 if row["symbol"] == "SKIP" else 120} for row in opening]
        result = calculate_portfolio_analytics(opening, current, [], 100, {"SKIP": 5, "KEEP": 2})
        result.update(broker="Webull", cashflow_audit={"verified": True, "external_flow_count": 0, "net_cash_change": "0", "reason": "audited"})
        result = value_period_analytics(exclude_analytics_symbols(result, {"SKIP"}), {"KEEP": 100})
        merged = merge_portfolio_analytics([result])
        self.assertEqual([row["symbol"] for row in merged["rows"]], ["KEEP"])
        self.assertEqual(Decimal(merged["total_pnl"]), 22)
        self.assertEqual(Decimal(merged["invested_value"]), 100)
        self.assertEqual(Decimal(merged["total_dividends"]), 2)
        self.assertEqual(Decimal(merged["total_funds"]), 330)
        self.assertAlmostEqual(float(merged["rows"][0]["fund_weight_pct"]), 120 / 330 * 100)
        self.assertIsNone(merged["return_methods"]["money_weighted"]["rate_pct"])
        self.assertIsNone(merged["return_methods"]["time_weighted"]["rate_pct"])

    def test_money_weighted_return_uses_cashflow_timing_and_is_not_annualized(self):
        start, end = datetime(2026, 8, 1, tzinfo=timezone.utc), datetime(2026, 8, 31, tzinfo=timezone.utc)
        flows = [{"time": "2026-08-16T00:00:00+00:00", "amount": "100"}]
        self.assertAlmostEqual(float(money_weighted_return(100, 231, flows, start, end)), 21)
        self.assertAlmostEqual(float(money_weighted_return(100, 200, flows, start, end)), 0)
        self.assertAlmostEqual(float(money_weighted_return(100, 171, flows, start, end)), -19)
        self.assertAlmostEqual(float(money_weighted_return(100, 110, [], start, end)), 10)
        self.assertIsNone(money_weighted_return(0, 110, [], start, end))
        self.assertIsNone(money_weighted_return(100, 231, flows))
        self.assertAlmostEqual(float(money_weighted_return(100, 231, [{**flows[0], "amount": "-100"}], start, end)), 341)
        self.assertIsNone(money_weighted_return(100, 200, [{**flows[0], "amount": "-350"},
            {"time": end.isoformat(), "amount": "250"}], start, end))

    def test_scoped_returns_remove_stock_assets_and_treat_its_purchases_as_withdrawals(self):
        opening = [{"symbol": "SKIP", "quantity": 1, "cost_price": 100},
            {"symbol": "KEEP", "quantity": 1, "cost_price": 100}]
        current = [{**opening[0], "quantity": 2, "last_price": 110}, {**opening[1], "last_price": 120}]
        fills = [{**trade("BUY", 1, 100, 16), "symbol": "SKIP"}]
        result = calculate_portfolio_analytics(opening, current, fills, 0)
        result.update(period_start="2026-08-01T14:00:00+00:00", as_of="2026-08-31T14:00:00+00:00", estimate_time_weighted=True,
            scope_cashflows_complete=True, scope_cashflows=[{"symbol": "SKIP", "time": fills[0]["filled_time_at"], "amount": "-100"}],
            cashflow_audit={"verified": True, "opening_cash": "100", "external_flow_count": 0, "reason": "audited"})
        result = value_period_analytics(exclude_analytics_symbols(result, {"SKIP"}), {"KEEP": 100})
        self.assertEqual(Decimal(result["opening_funds"]), 200)
        self.assertEqual(Decimal(result["return_funds"]), 120)
        self.assertEqual(Decimal(result["total_funds"]), 340)
        rate = float(result["return_methods"]["money_weighted"]["rate_pct"])
        growth = 1 + rate / 100
        self.assertAlmostEqual(200 * growth - 100 * growth ** .5, 120)
        self.assertAlmostEqual(float(result["return_methods"]["time_weighted"]["rate_pct"]), 20 / 150 * 100)
        self.assertTrue(result["return_methods"]["time_weighted"]["estimated"])

    def test_combined_dietz_uses_combined_capital_rather_than_averaging_account_rates(self):
        start, end = datetime(2026, 8, 1, tzinfo=timezone.utc), datetime(2026, 8, 31, tzinfo=timezone.utc)
        flows = [{"time": "2026-08-16T00:00:00+00:00", "amount": "100"}]
        self.assertAlmostEqual(float(modified_dietz_return(100, 231, flows, start, end)), 31 / 150 * 100)
        first = {"period_start": start.isoformat(), "as_of": end.isoformat(), "opening_funds": "100", "total_funds": "231", "external_flows": flows,
            "return_methods": {key: {"rate_pct": "21", "reason": "test", "estimated": key == "time_weighted"} for key in ("money_weighted", "time_weighted")}}
        second = {**first, "opening_funds": "200", "total_funds": "220", "external_flows": []}
        methods = aggregate_return_methods([first, second])
        self.assertAlmostEqual(float(methods["time_weighted"]["rate_pct"]), 51 / 350 * 100)
        self.assertTrue(methods["time_weighted"]["estimated"])
        self.assertIsNone(aggregate_return_methods([first, {**second, "period_start": "2026-08-02T00:00:00+00:00"}])["money_weighted"]["rate_pct"])

    def test_monthly_assumption_is_prorated_and_does_not_replace_actual_money_return(self):
        partial = monthly_contribution_flows(1200, datetime.fromisoformat("2026-08-16T12:00:00-04:00"), datetime.fromisoformat("2026-09-16T00:00:00-04:00"))
        self.assertEqual([Decimal(row["amount"]) for row in partial], [600, 600])
        start, end = "2026-08-01T00:00:00-04:00", "2026-09-01T00:00:00-04:00"
        result = calculate_portfolio_analytics([{"symbol": "TEST", "quantity": 1, "cost_price": 100}],
            [{"symbol": "TEST", "quantity": 1, "cost_price": 100, "last_price": 131}], [], 100)
        actual = [{"time": "2026-08-16T12:00:00-04:00", "amount": "100"}]
        result.update(period_start=start, as_of=end, estimate_time_weighted=True, monthly_contribution_usd="120",
            cashflow_audit={"verified": True, "opening_cash": "0", "external_flow_count": 1, "external_flows": actual, "reason": "audited"})
        valued = value_period_analytics(result, {"TEST": "100"})
        self.assertAlmostEqual(float(valued["return_methods"]["money_weighted"]["rate_pct"]), 21)
        self.assertAlmostEqual(float(valued["return_methods"]["time_weighted"]["rate_pct"]), 6.875)
        self.assertEqual(valued["external_flows"], actual)
        self.assertEqual(Decimal(valued["time_weighted_flows"][0]["amount"]), 120)
        second = {"period_start": start, "as_of": end, "opening_funds": "200", "total_funds": "220", "external_flows": [],
            "return_methods": {key: {"rate_pct": "10", "reason": "no flows"} for key in ("money_weighted", "time_weighted")}}
        merged = aggregate_return_methods([valued, second])
        self.assertAlmostEqual(float(merged["time_weighted"]["rate_pct"]), 31 / 360 * 100)
        self.assertIn("$120", merged["time_weighted"]["reason"])

    def test_excluded_security_cashflows_use_timed_net_dividends_and_cash_rounded_trades(self):
        start, end = datetime(2026, 8, 1, tzinfo=timezone.utc), datetime(2026, 8, 31, tzinfo=timezone.utc)
        dividend = {"date": "2026-08-10", "symbol": "TEST", "amount": "2", "currency": "USD", "recorded_at": "2026/08/10 17:00:00 HKT"}
        saved = {"period_start": "2026-08-01", "as_of": "2026-08-31", "source": "desktop_cashflow", "records": [dividend], "source_records": [dividend]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "dividends.json"
            path.write_text(json.dumps(saved), encoding="utf-8")
            flows, complete = get_webull_scope_cashflows([trade("BUY", ".5", "100.01", 2)], {"TEST"}, start, end, path)
            self.assertTrue(complete)
            self.assertEqual(Decimal(flows[0]["amount"]), Decimal("-50.01"))
            self.assertEqual(datetime.fromisoformat(flows[1]["time"]).hour, 17)
            older = {**dividend, "date": "2026-07-01", "recorded_at": "2026/07/01 17:00:00 HKT"}
            path.write_text(json.dumps({**saved, "source_records": [older, dividend]}), encoding="utf-8")
            self.assertTrue(get_webull_scope_cashflows([], {"TEST"}, start, end, path)[1])
            path.write_text(json.dumps({**saved, "source_records": []}), encoding="utf-8")
            self.assertFalse(get_webull_scope_cashflows([], {"TEST"}, start, end, path)[1])

    def test_limited_cash_history_changes_only_weighted_dates_and_preserves_simple_on_retry_failure(self):
        import server
        cfg = configparser.ConfigParser()
        cfg.read_dict({"analytics": {"estimate_time_weighted": "true"}})
        history = "2026-07-19T16:00:00+00:00"
        first_cash = datetime.fromisoformat("2026-08-01T00:00:00-04:00")
        def futu(_):
            result = calculate_portfolio_analytics([], [], [], 100)
            result.update(broker="Futu", filled_orders=0, warnings=[], cashflow_audit={"verified": True,
                "opening_cash": "100", "external_flows": [], "external_flow_count": 0, "reason": "audited"})
            return [result]
        for unavailable in (False, True):
            def webull(_, start, excluded):
                if start == first_cash and unavailable:
                    raise RuntimeError("broker temporarily unavailable")
                result = calculate_portfolio_analytics([{"symbol": "KEEP", "quantity": 1, "cost_price": 100}],
                    [{"symbol": "KEEP", "quantity": 1, "cost_price": 100, "last_price": 110}], [], 150)
                audit = {"verified": True, "opening_cash": "100", "external_flow_count": 1,
                    "external_flows": [{"time": "2026-09-15T14:00:00+00:00", "amount": "50"}], "reason": "audited"}
                if start < first_cash:
                    audit = {"verified": False, "reason": "Webull 入出金记录需更新或存在待核对的转账"}
                result.update(broker="Webull", filled_orders=0, warnings=[], cashflow_audit=audit)
                return result
            with tempfile.TemporaryDirectory() as directory:
                ledger = Path(directory) / "cash.json"
                ledger.write_text(json.dumps({"months": [{"start": first_cash.isoformat()}]}), encoding="utf-8")
                with patch.object(server, "config", cfg), patch.object(server, "WEBULL_CASH_LEDGER", ledger), \
                        patch.object(server, "ensure_cost_baseline", return_value={"snapshot_at": history}), \
                        patch.object(server, "get_webull_analytics", side_effect=webull) as get_webull, \
                        patch.object(server, "get_futu_analytics", side_effect=futu), \
                        patch.object(server, "get_opening_prices", return_value={"KEEP": "100"}):
                    result = server.get_portfolio_analytics("all")
                self.assertEqual(get_webull.call_count, 2)
                self.assertEqual(result["period_start"], server.ANALYTICS_HISTORY_START.isoformat())
                self.assertEqual(Decimal(result["total_pnl"]), 10)
                if unavailable:
                    self.assertIsNone(result["return_methods"]["money_weighted"]["rate_pct"])
                    self.assertTrue(result["warnings"])
                else:
                    self.assertEqual(result["return_methods"]["money_weighted"]["period_start"], first_cash.isoformat())
                    self.assertTrue(result["return_methods"]["money_weighted"]["coverage_limited"])
                    self.assertGreater(float(result["return_methods"]["money_weighted"]["rate_pct"]), 0)
                    self.assertTrue(result["return_methods"]["time_weighted"]["estimated"])

    def test_combined_money_weighted_return_is_recalculated_from_assets_and_flows(self):
        common = {"period_start": "2026-08-01T00:00:00+00:00", "as_of": "2026-08-31T00:00:00+00:00"}
        first = {**common, "opening_funds": "100", "total_funds": "231",
            "external_flows": [{"time": "2026-08-16T00:00:00+00:00", "amount": "100"}],
            "return_methods": {"money_weighted": {"rate_pct": "21", "reason": "audited"},
                "time_weighted": {"rate_pct": None, "reason": "missing flow-time NAV"}}}
        second = {**common, "opening_funds": "100", "total_funds": "121", "external_flows": [],
            "return_methods": {key: {"rate_pct": "21", "reason": "no flows"} for key in ("money_weighted", "time_weighted")}}
        methods = aggregate_return_methods([first, second])
        self.assertAlmostEqual(float(methods["money_weighted"]["rate_pct"]), 21)
        self.assertIsNone(methods["time_weighted"]["rate_pct"])
        self.assertEqual(aggregate_return_methods([first])["money_weighted"]["rate_pct"], "21")

    def test_webull_opening_cash_comes_from_reconciled_statement_and_stale_flows_are_rejected(self):
        start, end = datetime(2026, 8, 13, tzinfo=timezone.utc), datetime(2026, 8, 31, tzinfo=timezone.utc)
        flows = {"coverage_start": "2026-08-01", "as_of": "2026-08-31",
            "verified_at": "2026-08-31T00:00:00+00:00", "verified_cash_usd": "190",
            "external_flows": [{"time": "2026-08-15T00:00:00+00:00", "amount": "100", "currency": "USD", "kind": "DEPOSIT", "status": "COMPLETED"}],
            **{key: [] for key in ("withdrawals", "currency_exchanges", "fund_transfers", "security_transfers_in", "security_transfers_out")}}
        month = {"start": "2026-08-01T00:00:00+00:00", "end": "2026-09-01T00:00:00+00:00",
            "opening_cash": "100", "closing_cash": "190", "entries": [
                {"time": "2026-08-10T00:00:00+00:00", "amount": "-10"},
                {"time": "2026-08-15T00:00:00+00:00", "amount": "100"}]}
        with tempfile.TemporaryDirectory() as directory:
            ledger, external = Path(directory) / "ledger.json", Path(directory) / "flows.json"
            external.write_text(json.dumps(flows), encoding="utf-8")
            self.assertFalse(get_webull_cashflow_audit(start, end, ledger, external, 190)["verified"])
            ledger.write_text(json.dumps({"source": "monthly_statement", "months": [month]}), encoding="utf-8")
            audit = get_webull_cashflow_audit(start, end, ledger, external, 190)
            self.assertTrue(audit["verified"])
            self.assertEqual(Decimal(audit["opening_cash"]), 90)
            self.assertEqual(audit["external_flow_count"], 1)
            self.assertFalse(get_webull_cashflow_audit(start, end, ledger, external, 191)["verified"])
            self.assertFalse(get_webull_cashflow_audit(start, end, ledger, external, 190, datetime(2026, 8, 31, 1, tzinfo=timezone.utc))["verified"])
            self.assertFalse(get_webull_cashflow_audit(start, datetime(2026, 9, 1, tzinfo=timezone.utc), ledger, external, 190)["verified"])
            ledger.write_text(json.dumps({"source": "monthly_statement", "months": [{**month, "closing_cash": "191"}]}), encoding="utf-8")
            self.assertFalse(get_webull_cashflow_audit(start, end, ledger, external, 190)["verified"])

    def test_external_deposits_enable_money_return_without_inventing_time_return(self):
        result = calculate_portfolio_analytics([{"symbol": "TEST", "quantity": 1, "cost_price": 100}],
            [{"symbol": "TEST", "quantity": 1, "cost_price": 100, "last_price": 131}], [], 100)
        result.update(period_start="2026-08-01T00:00:00+00:00", as_of="2026-08-31T00:00:00+00:00",
            cashflow_audit={"verified": True, "opening_cash": "0", "external_flow_count": 1,
                "external_flows": [{"time": "2026-08-16T00:00:00+00:00", "amount": "100"}], "reason": "audited"})
        valued = value_period_analytics(result, {"TEST": 100})
        self.assertAlmostEqual(float(valued["return_methods"]["money_weighted"]["rate_pct"]), 21)
        self.assertIsNone(valued["return_methods"]["time_weighted"]["rate_pct"])

    def test_gift_shares_reconcile_without_creating_cash_investment(self):
        gift = {**trade("GIFT", ".25", 0, 2), "instrument_type": "EQUITY"}
        fills = [gift, trade("BUY", ".75", 100, 3), trade("SELL", 1, 120, 4)]
        result = calculate_portfolio_analytics([{"symbol": "TEST", "quantity": 1, "cost_price": 100}],
            [{"symbol": "TEST", "quantity": 1, "cost_price": "87.5", "last_price": 130}], fills)
        self.assertTrue(result["rows"][0]["reconciled"])
        self.assertEqual(Decimal(result["invested_value"]), 175)
        self.assertEqual(Decimal(result["total_realized_pnl"]), Decimal("32.5"))
        self.assertEqual(Decimal(result["total_dividends"]), 0)
        opening = opening_positions_at([{"symbol": "TEST", "quantity": 1, "cost_price": 100}], fills,
            datetime(2026, 8, 4, tzinfo=timezone.utc))
        self.assertEqual(Decimal(opening[0]["quantity"]), 2)
        self.assertEqual(Decimal(opening[0]["cost_price"]), Decimal("87.5"))

    def test_statement_gifts_validate_source_quantity_dates_and_duplicates(self):
        row = {**trade("GIFT", ".25", 0, 2), "event_id": "statement-award", "source": "monthly_statement",
            "currency": "USD", "instrument_type": "EQUITY"}
        start, end = datetime(2026, 8, 1, tzinfo=timezone.utc), datetime(2026, 8, 4, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            self.assertEqual(get_webull_stock_events(start, end, path), [])
            path.write_text(json.dumps({"events": [row]}), encoding="utf-8")
            self.assertEqual(get_webull_stock_events(start, end, path), [row])
            self.assertEqual(get_webull_stock_events(end, end, path), [])
            for events in ([row, row], [{**row, "filled_quantity": "NaN"}], [{**row, "source": "unverified"}],
                    [{**row, "filled_price": "5"}], [{**row, "filled_time_at": "2026-08-02T14:00:00"}]):
                path.write_text(json.dumps({"events": events}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    get_webull_stock_events(start, end, path)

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
