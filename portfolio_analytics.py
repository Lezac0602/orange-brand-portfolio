from collections import defaultdict
from calendar import monthrange
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import re
import math
from zoneinfo import ZoneInfo


PERIODS = {"3m": (3, "3个月"), "6m": (6, "6个月"), "1y": (12, "一年"), "all": (None, "全部")}


def option_contract(underlying, expiry, strike, kind, multiplier):
    expiry = datetime.strptime(expiry, "%Y-%m-%d").date()
    strike, multiplier = number(strike), number(multiplier)
    kind = {"PUT": "P", "CALL": "C", "P": "P", "C": "C"}.get(str(kind).upper())
    underlying = str(underlying).upper()
    if not kind or strike <= 0 or multiplier <= 0 or not re.fullmatch(r"[A-Z][A-Z0-9.-]*", underlying) or strike * 1000 != int(strike * 1000):
        raise ValueError("期权合约信息不完整，请核对标的、行权价、到期日和合约乘数")
    symbol = f"{underlying}{expiry:%y%m%d}{kind}{int(strike * 1000):08d}"
    if multiplier != 100:
        symbol += "X" + str(multiplier.normalize())
    return {"symbol": symbol, "instrument_type": "OPTION", "underlying": underlying,
        "expiry": expiry.isoformat(), "strike": f"{strike.normalize():f}", "option_type": kind,
        "multiplier": f"{multiplier.normalize():f}", "display_name": f"{underlying} {expiry} ${strike.normalize():f} {'看跌' if kind == 'P' else '看涨'}"}


def futu_instrument(code):
    symbol = str(code).upper().removeprefix("US.")
    match = re.fullmatch(r"([A-Z][A-Z0-9.-]*?)(\d{6})([CP])(\d+)", symbol)
    if not match:
        return {"symbol": symbol, "instrument_type": "EQUITY", "multiplier": "1"}
    root, expiry, kind, strike = match.groups()
    # Adjusted contracts need their actual deliverable, rather than an assumed 100 shares.
    if root[-1].isdigit():
        raise ValueError(f"富途调整期权 {symbol} 需核对合约乘数与交割物")
    return option_contract(root, datetime.strptime(expiry, "%y%m%d").date().isoformat(), Decimal(strike) / 1000, kind, 100)


def futu_quote_code(symbol):
    match = re.fullmatch(r"([A-Z][A-Z0-9.-]*?)(\d{6})([CP])(\d{8})", symbol)
    if match:
        root, expiry, kind, strike = match.groups()
        return f"US.{root}{expiry}{kind}{int(strike)}"
    return "US." + symbol


def instrument_fields(row):
    return {key: row[key] for key in ("instrument_type", "underlying", "expiry", "strike", "option_type", "multiplier", "display_name") if key in row}


def analytics_window(period, now, history_start):
    if period not in PERIODS:
        raise ValueError("统计区间请选择：3个月、6个月、一年或全部")
    months, label = PERIODS[period]
    requested = None
    if months is not None:
        day = now.astimezone(ZoneInfo("Asia/Hong_Kong")).date()
        year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
        month += 1
        requested = datetime(year, month, min(day.day, monthrange(year, month)[1]), tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)
    return {"period": period, "period_label": label,
        "requested_period_start": requested.isoformat() if requested else None,
        "period_start": max(history_start, requested).isoformat() if requested else history_start.isoformat(),
        "history_start": history_start.isoformat(), "coverage_limited": bool(requested and requested < history_start)}


def opening_positions_at(positions, fills, start):
    _, book, _ = replay_fills(positions, [row for row in fills if order_time(row) < start])
    return [{"symbol": symbol, **instrument_fields(row), "quantity": str(row["quantity"]), "cost_price": str(row["cost"] / row["quantity"] / number(row.get("multiplier", 1)))}
        for symbol, row in book.items() if row["quantity"]]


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
        item = merged.setdefault(symbol, {"symbol": symbol, **instrument_fields(row), "quantity": Decimal(0),
            "cost_value": Decimal(0), "market_value": Decimal(0), "unrealized_profit_loss": Decimal(0)})
        qty = number(row.get("quantity"))
        multiplier = number(row.get("multiplier", 1))
        cost = qty * number(row.get("cost_price")) * multiplier
        value = number(row["market_value"]) if "market_value" in row else qty * number(row.get("last_price")) * multiplier
        item["quantity"] += qty
        item["cost_value"] += cost
        item["market_value"] += value
        item["unrealized_profit_loss"] += number(row["unrealized_profit_loss"]) if row.get("unrealized_profit_loss") is not None else value - cost
    for row in merged.values():
        units = row["quantity"] * number(row.get("multiplier", 1))
        row["cost_price"] = row["cost_value"] / units if units else Decimal(0)
        row["last_price"] = row["market_value"] / units if units else Decimal(0)
    return merged


def replay_fills(opening_positions, fills):
    opening = combine_positions(opening_positions)
    book = {symbol: {**instrument_fields(row), "quantity": row["quantity"], "cost": row["cost_value"]} for symbol, row in opening.items()}
    stats = defaultdict(lambda: {"buy_quantity": Decimal(0), "buy_cost": Decimal(0),
        "realized": Decimal(0), "unmatched_sell": Decimal(0), "quantity_factor": Decimal(1)})
    for order in sorted(fills, key=lambda row: order_time(row) or datetime.min.replace(tzinfo=timezone.utc)):
        symbol = str(order.get("symbol", "")).upper()
        side = str(order.get("side", "")).upper()
        qty, price = number(order.get("filled_quantity")), number(order.get("filled_price"))
        is_option = order.get("instrument_type") == "OPTION"
        if side == "GIFT" and not is_option:
            # Broker awards add shares without a cash purchase.
            side, price = "BUY", Decimal(0)
        if symbol and side == "SPLIT" and not is_option and number(order.get("share_factor")) > 0:
            factor = number(order["share_factor"])
            if symbol in book:
                book[symbol]["quantity"] *= factor
            stats[symbol]["buy_quantity"] *= factor
            stats[symbol]["quantity_factor"] *= factor
            continue
        if not symbol or qty <= 0 or side not in {"BUY", "SELL", "SHORT", "SELL_SHORT", "BUY_BACK"}:
            continue
        position = book.setdefault(symbol, {**instrument_fields(order), "quantity": Decimal(0), "cost": Decimal(0)})
        item = stats[symbol]
        if is_option or side in {"SHORT", "SELL_SHORT", "BUY_BACK"} or position["quantity"] < 0:
            direction = Decimal(1) if side in {"BUY", "BUY_BACK"} else Decimal(-1)
            price *= number(order.get("multiplier", 1))
            if position["quantity"] * direction < 0:
                matched = min(qty, abs(position["quantity"]))
                average = position["cost"] / position["quantity"]
                item["realized"] += matched * (average - price) * direction
                position["cost"] += direction * matched * average
                position["quantity"] += direction * matched
                qty -= matched
            if qty and (side == "BUY_BACK" or (not is_option and side == "SELL")):
                item["unmatched_sell"] += qty
            elif qty:
                position["quantity"] += direction * qty
                position["cost"] += direction * qty * price
                item["buy_quantity"] += qty
                item["buy_cost"] += qty * price
            continue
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


def summarize(rows, total_cash, account_funds=None):
    market = sum((number(row["market_value"]) for row in rows), Decimal(0))
    funds = market + number(total_cash) if account_funds is None else number(account_funds)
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
    verified = [row for row in rows if row["total_pnl"] is not None]
    verified_pnl = sum((number(row["total_pnl"]) for row in verified), Decimal(0))
    verified_cost = sum((number(row["invested_value"]) for row in verified), Decimal(0))
    return {**totals, "rows": rows, "total_market_value": str(market), "total_funds": str(funds),
        "total_cash": str(total_cash), "invested_value": str(invested),
        "total_dividend_pct": str(number(dividends) / invested * 100) if dividends is not None and invested else None,
        "invested_fund_weight_pct": str(market / funds * 100 if funds else 0),
        "return_methods": {
            "simple": {"rate_pct": str(number(pnl) / invested * 100) if pnl is not None and invested else None, "pnl": pnl,
                "verified_rate_pct": str(verified_pnl / verified_cost * 100) if verified_cost else None,
                "verified_pnl": str(verified_pnl), "verified_cost": str(verified_cost),
                "excluded_symbols": [row["symbol"] for row in rows if row["total_pnl"] is None],
                "reason": "待核对交易或期初数据：" + "、".join(row["symbol"] for row in rows if row["total_pnl"] is None) if pnl is None else "区间总盈亏 ÷ 累计投入成本；未年化"},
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
        calculated = book.get(symbol, {"quantity": Decimal(0), "cost": Decimal(0)})
        metadata = instrument_fields(live or calculated)
        multiplier = number(metadata.get("multiplier", 1))
        is_option = metadata.get("instrument_type") == "OPTION"
        historical_qty = abs(number(initial.get("quantity"))) * item["quantity_factor"] + item["buy_quantity"]
        invested = abs(number(initial.get("cost_value"))) + item["buy_cost"]
        calculated_cost = calculated["cost"] / calculated["quantity"] / multiplier if calculated["quantity"] else Decimal(0)
        reconciled = (abs(calculated["quantity"] - qty) <= Decimal("0.00001")
            and (not qty or abs(calculated_cost - position_cost) <= Decimal("0.03")) and not item["unmatched_sell"])
        # An unmatched sale or corporate action needs a statement, not a zero-cost sale.
        realized = item["realized"] if reconciled else None
        dividend = Decimal(0) if is_option else (number(dividends.get(symbol)) if dividends_complete else None)
        pnl = unrealized + realized + dividend if realized is not None and dividend is not None else None
        rows.append({"symbol": symbol, **metadata, "quantity": str(qty), "market_value": str(number(live.get("market_value"))),
            "opening_quantity": str(number(initial.get("quantity"))), "opening_cost_value": str(number(initial.get("cost_value"))),
            "position_value": str(qty * position_cost * multiplier), "historical_quantity": str(historical_qty),
            "position_cost": str(position_cost) if qty else None,
            "historical_cost": str(invested / historical_qty / multiplier) if historical_qty else None,
            "last_price": str(live.get("last_price")) if qty else None,
            "unrealized_pnl": str(unrealized), "unrealized_pnl_pct": str(unrealized / abs(qty * position_cost * multiplier) * 100) if qty * position_cost else None,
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


def money_weighted_return(opening, closing, flows, start=None, end=None):
    opening, closing = float(number(opening)), float(number(closing))
    if not math.isfinite(opening) or not math.isfinite(closing) or opening <= 0 or closing <= 0:
        return None
    if not flows:
        return str((closing / opening - 1) * 100)
    if start is None or end is None or start.utcoffset() is None or end.utcoffset() is None or end <= start:
        return None
    weighted = []
    for row in flows:
        try:
            at, amount = datetime.fromisoformat(row["time"]), float(Decimal(str(row["amount"])))
        except (ValueError, KeyError, TypeError, ArithmeticError):
            return None
        if at.utcoffset() is None or not start <= at <= end or not math.isfinite(amount):
            return None
        weighted.append((amount, (end - at).total_seconds() / (end - start).total_seconds()))
    opening += sum(amount for amount, weight in weighted if weight == 1)
    closing -= sum(amount for amount, weight in weighted if weight == 0)
    weighted = [(amount, weight) for amount, weight in weighted if 0 < weight < 1 and amount]
    if opening <= 0 or closing <= 0:
        return None
    def terminal_value(log_growth):
        return opening * math.exp(log_growth) + sum(amount * math.exp(log_growth * weight) for amount, weight in weighted)
    low, high = -64.0, 64.0
    if any(amount < 0 for amount, _ in weighted):
        # Prove there is no earlier root, and a strictly increasing value above the lower bound.
        for power in range(43):
            growth = 2.0 ** -power
            upper_value = opening * growth + sum(amount * growth ** weight for amount, weight in weighted if amount > 0)
            derivative = opening + sum(amount * weight * growth ** (weight - 1) for amount, weight in weighted if amount < 0)
            if upper_value < closing and derivative > 0:
                low = math.log(growth)
                break
        else:
            return None
    if not terminal_value(low) <= closing <= terminal_value(high):
        return None
    for _ in range(100):
        middle = (low + high) / 2
        if terminal_value(middle) < closing:
            low = middle
        else:
            high = middle
    return str(math.expm1((low + high) / 2) * 100)


def modified_dietz_return(opening, closing, flows, start, end):
    if not start or not end or end <= start:
        return None
    opening, closing = number(opening), number(closing)
    net, weighted = Decimal(0), Decimal(0)
    try:
        for row in flows:
            at, amount = datetime.fromisoformat(row["time"]), Decimal(row["amount"])
            if at.utcoffset() is None or not start <= at <= end or not amount.is_finite():
                return None
            net += amount
            weighted += amount * Decimal(str((end - at).total_seconds() / (end - start).total_seconds()))
    except (ValueError, KeyError, TypeError, ArithmeticError):
        return None
    denominator = opening + weighted
    return str((closing - opening - net) / denominator * 100) if opening > 0 and closing > 0 and denominator > 0 else None


def monthly_contribution_flows(amount, start, end):
    amount = Decimal(str(amount))
    if not amount.is_finite() or amount <= 0 or end <= start:
        raise ValueError("月均投入及统计区间无效")
    month = start.astimezone(ZoneInfo("America/New_York")).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    flows = []
    while month < end:
        following = month.replace(year=month.year + 1, month=1) if month.month == 12 else month.replace(month=month.month + 1)
        first, last = max(start, month.astimezone(timezone.utc)), min(end, following.astimezone(timezone.utc))
        duration = (last - first).total_seconds()
        if duration > 0:
            fraction = Decimal(str(duration)) / Decimal(str((following.astimezone(timezone.utc) - month.astimezone(timezone.utc)).total_seconds()))
            # Uniform contributions have the same Dietz weight as one contribution at the interval midpoint.
            flows.append({"time": (first + (last - first) / 2).isoformat(),
                "amount": str((amount * fraction).quantize(Decimal(".01"), rounding=ROUND_HALF_UP))})
        month = following
    return flows


def exclude_analytics_symbols(result, symbols):
    excluded = sorted({row["symbol"] for row in result["rows"] if row["symbol"] in symbols})
    if not excluded:
        return result
    rows = [row for row in result["rows"] if row["symbol"] not in symbols]
    funds = result["total_funds"]
    audit = dict(result.get("cashflow_audit", {}))
    if audit.get("verified") and result.get("scope_cashflows_complete"):
        flows = audit.get("external_flows", []) + [row for row in result.get("scope_cashflows", []) if row["symbol"] in excluded]
        audit.update(external_flows=flows, external_flow_count=len(flows))
        audit["reason"] += "；不含 " + "、".join(excluded) + "，对应买卖本金及净分红按统计范围的资金进出处理；含账户费用"
    else:
        audit = {"verified": False, "reason": "统计不含 " + "、".join(excluded) + "，需核对对应的资金进出及期初现金"}
    return {**result, **summarize(rows, result["total_cash"], funds),
        "account_funds": funds, "return_funds": str(number(result["total_cash"]) + sum((number(row["market_value"]) for row in rows), Decimal(0))),
        "excluded_symbols": excluded, "cashflow_audit": audit}


def value_period_analytics(result, prices):
    rows = result["rows"]
    for row in rows:
        qty = number(row["opening_quantity"])
        price = prices.get(row["symbol"])
        opening_pnl = qty * number(price) * number(row.get("multiplier", 1)) - number(row["opening_cost_value"]) if price is not None else (None if qty else Decimal(0))
        row["opening_unrealized_pnl"] = str(opening_pnl) if opening_pnl is not None else None
        pnl = number(row["total_pnl"]) - opening_pnl if row["total_pnl"] is not None and opening_pnl is not None else None
        row["total_pnl"] = str(pnl) if pnl is not None else None
        row["total_pnl_pct"] = str(pnl / number(row["invested_value"]) * 100) if pnl is not None and number(row["invested_value"]) else None
    recalculated = summarize(rows, result["total_cash"], result.get("account_funds"))
    if result["total_dividends"] is None:
        recalculated["total_dividends"] = recalculated["total_dividend_pct"] = None
        recalculated["total_pnl"] = recalculated["return_methods"]["simple"]["rate_pct"] = recalculated["return_methods"]["simple"]["pnl"] = None
    result = {**result, **recalculated}
    audit = result.get("cashflow_audit")
    if audit is not None:
        reason = audit["reason"]
        money_rate, time_rate = None, None
        if audit.get("verified") and all(row["reconciled"] and row["opening_unrealized_pnl"] is not None for row in rows):
            opening_cash = number(audit["opening_cash"]) if "opening_cash" in audit else number(result["total_cash"]) - number(audit["net_cash_change"])
            opening_market = sum((number(row["opening_quantity"]) * number(prices.get(row["symbol"])) * number(row.get("multiplier", 1)) for row in rows), Decimal(0))
            opening_funds = opening_cash + opening_market
            result["opening_funds"] = str(opening_funds)
            closing_funds = result.get("return_funds", result["total_funds"])
            result["return_funds"] = closing_funds
            if opening_funds > 0 and number(closing_funds) > 0:
                flows = audit.get("external_flows", [])
                if len(flows) == audit.get("external_flow_count"):
                    result["external_flows"] = flows
                    money_rate = money_weighted_return(opening_funds, closing_funds, flows,
                        datetime.fromisoformat(result["period_start"]) if result.get("period_start") else None,
                        datetime.fromisoformat(result["as_of"]) if result.get("as_of") else None)
                time_rate = money_rate if audit.get("external_flow_count") == 0 else None
                if money_rate is None:
                    reason = "现金流时点不完整或无法确定唯一 IRR，暂不能计算资金加权收益率"
                elif flows:
                    reason += "；按资金进出时间计算区间 IRR，未年化"
                else:
                    reason += "；收益未年化"
            else:
                reason = "期初或期末美元净资产非正，暂不能计算加权收益率"
        elif audit.get("verified"):
            reason = "持仓、分红或期初价格未完整核对，暂不能计算加权收益率"
        result["return_methods"]["money_weighted"] = {"rate_pct": money_rate, "reason": reason}
        result["return_methods"]["time_weighted"] = {"rate_pct": time_rate,
            "reason": "缺少每次外部现金流发生时的历史账户净值" if money_rate is not None and time_rate is None else reason}
        if money_rate is not None and time_rate is None and result.get("estimate_time_weighted"):
            first, last = datetime.fromisoformat(result["period_start"]), datetime.fromisoformat(result["as_of"])
            time_flows = result["external_flows"]
            assumption = ""
            if result.get("monthly_contribution_usd") is not None:
                time_flows = [flow for flow in time_flows if flow.get("symbol")] + monthly_contribution_flows(result["monthly_contribution_usd"], first, last)
                assumption = f"假设每月投入 ${number(result['monthly_contribution_usd']):,.0f}，月内均匀投入，首尾不足整月按天折算；"
            result["time_weighted_flows"] = time_flows
            rate = modified_dietz_return(result["opening_funds"], result["return_funds"], time_flows, first, last)
            result["return_methods"]["time_weighted"] = {"rate_pct": rate, "estimated": True, "method": "modified_dietz",
                "assumption": assumption, "reason": assumption + "Modified Dietz 近似值；缺少现金流时点净值，非精确时间加权收益；未年化"}
    return result


def option_profit_summary(rows):
    options = [row for row in rows if row.get("instrument_type") == "OPTION"]
    groups = {"combined": options}
    for row in options:
        for source in row.get("brokers", []):
            groups.setdefault(source["broker"], []).append(source)
    totals = {}
    for broker, items in groups.items():
        totals[broker] = {key: str(sum((number(item[key]) for item in items), Decimal(0)))
            if all(item[key] is not None for item in items) else None
            for key in ("realized_pnl", "unrealized_pnl", "total_pnl")}
    return {**totals.pop("combined"), "by_broker": totals, "contracts": len(options)}


def aggregate_return_methods(accounts):
    methods = {}
    for method in ("money_weighted", "time_weighted"):
        missing = [item["return_methods"][method]["reason"] for item in accounts if item["return_methods"][method]["rate_pct"] is None]
        rate = None
        reason = "；".join(dict.fromkeys(missing))
        if not missing:
            if len(accounts) == 1:
                methods[method] = dict(accounts[0]["return_methods"][method])
                continue
            opening = sum((number(item["opening_funds"]) for item in accounts), Decimal(0))
            closing = sum((number(item.get("return_funds", item["total_funds"])) for item in accounts), Decimal(0))
            flows = [flow for item in accounts for flow in (item.get("time_weighted_flows", item.get("external_flows", [])) if method == "time_weighted" else item.get("external_flows", []))]
            first = accounts[0]
            if any(item.get("period_start") != first.get("period_start") or item.get("as_of") != first.get("as_of") for item in accounts):
                methods[method] = {"rate_pct": None, "reason": "两家加权收益率的统计区间不一致"}
                continue
            if method == "money_weighted" or not flows:
                rate = money_weighted_return(opening, closing, flows,
                    datetime.fromisoformat(first["period_start"]) if first.get("period_start") else None,
                    datetime.fromisoformat(first["as_of"]) if first.get("as_of") else None)
                reason = "Webull + 富途合并美元净资产及资金进出，按实际时间计算区间 IRR；含账户费用；未年化" if flows else "Webull + 富途区间无外部现金流，按合并美元净资产计算；未年化"
                checked = sorted({item["cashflow_audit"]["as_of"] for item in accounts if item.get("cashflow_audit", {}).get("as_of")})
                if checked:
                    reason += "；入出金核对至 " + "、".join(checked)
            elif any(item["return_methods"][method].get("estimated") for item in accounts):
                rate = modified_dietz_return(opening, closing, flows, datetime.fromisoformat(first["period_start"]), datetime.fromisoformat(first["as_of"]))
                methods[method] = {"rate_pct": rate, "estimated": True, "method": "modified_dietz",
                    "reason": "Webull + 富途合并；" + "".join(dict.fromkeys(item["return_methods"][method].get("assumption", "") for item in accounts)) + "Modified Dietz 近似值，非精确时间加权收益；未年化"}
                continue
            else:
                reason = "合并时间加权收益率需两家在每次外部现金流发生时的历史净值"
        methods[method] = {"rate_pct": rate, "reason": reason}
    return methods


def merge_portfolio_analytics(results):
    merged = {}
    for result in results:
        for source in result["rows"]:
            row = merged.setdefault(source["symbol"], {"symbol": source["symbol"], **instrument_fields(source), "brokers": [], "reconciled": True,
                **{key: Decimal(0) for key in ("quantity", "market_value", "position_value", "historical_quantity", "invested_value", "unrealized_pnl", "realized_pnl", "dividends", "total_pnl")}})
            row["brokers"].append({"broker": result.get("broker", ""), "dividends_included": result.get("dividends_included", True), **source})
            row["reconciled"] &= source["reconciled"]
            for key in ("quantity", "market_value", "position_value", "historical_quantity", "invested_value", "unrealized_pnl", "realized_pnl", "dividends", "total_pnl"):
                row[key] = row[key] + number(source[key]) if row[key] is not None and source[key] is not None else None
    rows = []
    for row in merged.values():
        qty, invested, position = row["quantity"], row["invested_value"], row["position_value"]
        multiplier = number(row.get("multiplier", 1))
        row.update({"position_cost": position / qty / multiplier if qty else None,
            "historical_cost": invested / row["historical_quantity"] / multiplier if row["historical_quantity"] else None,
            "last_price": row["market_value"] / qty / multiplier if qty else None,
            "unrealized_pnl_pct": row["unrealized_pnl"] / abs(position) * 100 if position else None,
            "dividend_pct": row["dividends"] / invested * 100 if row["dividends"] is not None and invested else None,
            "total_pnl_pct": row["total_pnl"] / invested * 100 if row["total_pnl"] is not None and invested else None})
        rows.append({key: str(value) if isinstance(value, Decimal) else value for key, value in row.items()})
    result = summarize(rows, sum((number(item["total_cash"]) for item in results), Decimal(0)),
        sum((number(item["total_funds"]) for item in results), Decimal(0)))
    for source in results:
        if source["total_dividends"] is None:
            result["total_dividends"] = result["total_dividend_pct"] = None
        if source["total_pnl"] is None:
            result["total_pnl"] = result["return_methods"]["simple"]["rate_pct"] = result["return_methods"]["simple"]["pnl"] = None
    result["option_summary"] = option_profit_summary(rows)
    result["dividends_excluded_brokers"] = sorted({item.get("broker", "") for item in results if not item.get("dividends_included", True)})
    result["return_methods"].update(aggregate_return_methods(results))
    result["broker_return_methods"] = {}
    for broker in {item.get("broker", "") for item in results}:
        accounts = [item for item in results if item.get("broker", "") == broker]
        result["broker_return_methods"][broker] = aggregate_return_methods(accounts)
    return result
