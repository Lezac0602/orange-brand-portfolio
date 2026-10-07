from decimal import Decimal

from server import calculate_portfolio_analytics


opening = [{"symbol": "TEST", "quantity": "10", "cost_price": "10"}]
current = [{
    "symbol": "TEST",
    "quantity": "8",
    "cost_price": "10.5",
    "last_price": "14",
    "unrealized_profit_loss": "28",
}]
fills = [
    {
        "symbol": "TEST",
        "side": "SELL",
        "filled_quantity": "4",
        "filled_price": "15",
        "filled_time_at": "2026-07-21T01:00:00Z",
    },
    {
        "symbol": "TEST",
        "side": "BUY",
        "filled_quantity": "2",
        "filled_price": "12",
        "filled_time_at": "2026-07-22T01:00:00Z",
    },
]

result = calculate_portfolio_analytics(opening, current, fills, Decimal("88"))
row = result["rows"][0]
assert row["reconciled"]
assert Decimal(row["historical_cost"]).quantize(Decimal("0.01")) == Decimal("10.33")
assert Decimal(row["realized_pnl"]) == Decimal("20")
assert Decimal(row["total_pnl"]) == Decimal("48")
assert Decimal(row["fund_weight_pct"]) == Decimal("56")
assert Decimal(row["unrealized_pnl_pct"]).quantize(Decimal("0.01")) == Decimal("33.33")
assert Decimal(row["total_pnl_pct"]).quantize(Decimal("0.01")) == Decimal("38.71")
assert Decimal(result["return_methods"]["simple"]["rate_pct"]).quantize(Decimal("0.01")) == Decimal("38.71")
assert result["return_methods"]["money_weighted"]["rate_pct"] is None
assert result["return_methods"]["time_weighted"]["rate_pct"] is None
print("portfolio analytics check passed")
