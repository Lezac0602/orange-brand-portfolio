from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal


def number(value):
    try:
        result = Decimal(str(value or "0"))
        return result if result.is_finite() else Decimal("0")
    except Exception:
        return Decimal("0")


def order_time(order):
    value = order.get("filled_time_at") or order.get("place_time_at")
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def combine_positions(positions):
    merged = {}
    for row in positions:
        symbol = str(row.get("symbol", "")).upper()
        if not symbol:
            continue
        item = merged.setdefault(symbol, {"symbol": symbol, "quantity": Decimal(0),
            "cost_value": Decimal(0), "market_value": Decimal(0), "unrealized_profit_loss": Decimal(0)})
        qty = number(row.get("quantity"))
        cost = qty * number(row.get("cost_price"))
        value = number(row["market_value"]) if "market_value" in row else qty * number(row.get("last_price"))
        item["quantity"] += qty
        item["cost_value"] += cost
        item["market_value"] += value
        item["unrealized_profit_loss"] += number(row["unrealized_profit_loss"]) if row.get("unrealized_profit_loss") is not None else value - cost
    for row in merged.values():
        row["cost_price"] = row["cost_value"] / row["quantity"] if row["quantity"] else Decimal(0)
        row["last_price"] = row["market_value"] / row["quantity"] if row["quantity"] else Decimal(0)
    return merged


def replay_fills(opening_positions, fills):
    opening = combine_positions(opening_positions)
    book = {symbol: {"quantity": row["quantity"], "cost": row["cost_value"]} for symbol, row in opening.items()}
    stats = defaultdict(lambda: {"buy_quantity": Decimal(0), "buy_cost": Decimal(0),
        "realized": Decimal(0), "unmatched_sell": Decimal(0)})
    for order in sorted(fills, key=lambda row: order_time(row) or datetime.min.replace(tzinfo=timezone.utc)):
        symbol = str(order.get("symbol", "")).upper()
        side = str(order.get("side", "")).upper()
        qty, price = number(order.get("filled_quantity")), number(order.get("filled_price"))
        if not symbol or qty <= 0 or side not in {"BUY", "SELL"}:
            continue
        position = book.setdefault(symbol, {"quantity": Decimal(0), "cost": Decimal(0)})
        item = stats[symbol]
        if side == "BUY":
            position["quantity"] += qty
            position["cost"] += qty * price
            item["buy_quantity"] += qty
            item["buy_cost"] += qty * price
        else:
            matched = min(qty, max(position["quantity"], Decimal(0)))
            if matched:
                average = position["cost"] / position["quantity"]
                item["realized"] += matched * (price - average)
                position["cost"] -= matched * average
                position["quantity"] -= matched
            item["unmatched_sell"] += qty - matched
    return opening, book, stats


def summarize(rows, total_cash):
    market = sum((number(row["market_value"]) for row in rows), Decimal(0))
    funds = market + number(total_cash)
    invested = sum((number(row["invested_value"]) for row in rows), Decimal(0))
    for row in rows:
        row["weight_pct"] = str(number(row["market_value"]) / market * 100 if market else 0)
        row["fund_weight_pct"] = str(number(row["market_value"]) / funds * 100 if funds else 0)
    rows.sort(key=lambda row: (-number(row["market_value"]), row["symbol"]))
    totals = {}
    for key in ("unrealized_pnl", "realized_pnl", "dividends", "total_pnl"):
        totals["total_" + key] = str(sum((number(row[key]) for row in rows), Decimal(0))) if all(row[key] is not None for row in rows) else None
    pnl = totals["total_total_pnl"]
    totals["total_pnl"] = totals.pop("total_total_pnl")
    dividends = totals["total_dividends"]
    return {**totals, "rows": rows, "total_market_value": str(market), "total_funds": str(funds),
        "total_cash": str(total_cash), "invested_value": str(invested),
        "total_dividend_pct": str(number(dividends) / invested * 100) if dividends is not None and invested else None,
        "invested_fund_weight_pct": str(market / funds * 100 if funds else 0),
        "return_methods": {
            "simple": {"rate_pct": str(number(pnl) / invested * 100) if pnl is not None and invested else None, "pnl": pnl},
            "money_weighted": {"rate_pct": None, "reason": "缺少两家券商完整的入金/出金时间序列"},
            "time_weighted": {"rate_pct": None, "reason": "缺少现金流节点的历史账户净值"},
        }}


def calculate_portfolio_analytics(opening_positions, current_positions, fills, total_cash=Decimal(0),
                                  dividends=None, dividends_complete=True):
    opening, book, stats = replay_fills(opening_positions, fills)
    current = combine_positions(current_positions)
    dividends = dividends or {}
    rows = []
    for symbol in set(opening) | set(stats) | set(current) | set(dividends):
        live = current.get(symbol, {})
        qty = number(live.get("quantity"))
        position_cost = number(live.get("cost_price"))
        unrealized = number(live.get("unrealized_profit_loss"))
        item = stats[symbol]
        initial = opening.get(symbol, {})
        historical_qty = number(initial.get("quantity")) + item["buy_quantity"]
        invested = number(initial.get("cost_value")) + item["buy_cost"]
        calculated = book.get(symbol, {"quantity": Decimal(0), "cost": Decimal(0)})
        calculated_cost = calculated["cost"] / calculated["quantity"] if calculated["quantity"] else Decimal(0)
        reconciled = (abs(calculated["quantity"] - qty) <= Decimal("0.00001")
            and (not qty or abs(calculated_cost - position_cost) <= Decimal("0.03")) and not item["unmatched_sell"])
        # An unmatched sale or corporate action needs a statement, not a zero-cost sale.
        realized = item["realized"] if reconciled else None
        dividend = number(dividends.get(symbol)) if dividends_complete else None
        pnl = unrealized + realized + dividend if realized is not None and dividend is not None else None
        rows.append({"symbol": symbol, "quantity": str(qty), "market_value": str(number(live.get("market_value"))),
            "position_value": str(qty * position_cost), "historical_quantity": str(historical_qty),
            "position_cost": str(position_cost) if qty else None,
            "historical_cost": str(invested / historical_qty) if historical_qty else None,
            "last_price": str(live.get("last_price")) if qty else None,
            "unrealized_pnl": str(unrealized), "unrealized_pnl_pct": str(unrealized / (qty * position_cost) * 100) if qty * position_cost else None,
            "realized_pnl": str(realized) if realized is not None else None,
            "dividends": str(dividend) if dividend is not None else None,
            "dividend_pct": str(dividend / invested * 100) if dividend is not None and invested else None,
            "total_pnl": str(pnl) if pnl is not None else None,
            "total_pnl_pct": str(pnl / invested * 100) if pnl is not None and invested else None,
            "invested_value": str(invested), "reconciled": bool(reconciled)})
    result = summarize(rows, total_cash)
    if not dividends_complete:
        result["total_dividends"] = result["total_dividend_pct"] = None
        result["total_pnl"] = result["return_methods"]["simple"]["rate_pct"] = result["return_methods"]["simple"]["pnl"] = None
    return result


def merge_portfolio_analytics(results):
    merged = {}
    for result in results:
        for source in result["rows"]:
            row = merged.setdefault(source["symbol"], {"symbol": source["symbol"], "brokers": [], "reconciled": True,
                **{key: Decimal(0) for key in ("quantity", "market_value", "position_value", "historical_quantity", "invested_value", "unrealized_pnl", "realized_pnl", "dividends", "total_pnl")}})
            row["brokers"].append({"broker": result.get("broker", ""), **source})
            row["reconciled"] &= source["reconciled"]
            for key in ("quantity", "market_value", "position_value", "historical_quantity", "invested_value", "unrealized_pnl", "realized_pnl", "dividends", "total_pnl"):
                row[key] = row[key] + number(source[key]) if row[key] is not None and source[key] is not None else None
    rows = []
    for row in merged.values():
        qty, invested, position = row["quantity"], row["invested_value"], row["position_value"]
        row.update({"position_cost": position / qty if qty else None,
            "historical_cost": invested / row["historical_quantity"] if row["historical_quantity"] else None,
            "last_price": row["market_value"] / qty if qty else None,
            "unrealized_pnl_pct": row["unrealized_pnl"] / position * 100 if position else None,
            "dividend_pct": row["dividends"] / invested * 100 if row["dividends"] is not None and invested else None,
            "total_pnl_pct": row["total_pnl"] / invested * 100 if row["total_pnl"] is not None and invested else None})
        rows.append({key: str(value) if isinstance(value, Decimal) else value for key, value in row.items()})
    result = summarize(rows, sum((number(item["total_cash"]) for item in results), Decimal(0)))
    for source in results:
        if source["total_dividends"] is None:
            result["total_dividends"] = result["total_dividend_pct"] = None
        if source["total_pnl"] is None:
            result["total_pnl"] = result["return_methods"]["simple"]["rate_pct"] = result["return_methods"]["simple"]["pnl"] = None
    return result
