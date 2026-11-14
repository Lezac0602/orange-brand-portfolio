import csv
import io
import json
import re
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from portfolio_analytics import combine_positions, futu_instrument, futu_quote_code, number, opening_positions_at, order_time, replay_fills


HISTORY_LOCK = threading.Lock()
IMPORT_LOCK = threading.Lock()
PRICE_LOCK = threading.Lock()
ACTION_LOCK = threading.Lock()
US_TIME = ZoneInfo("America/New_York")


def get_webull_scope_cashflows(fills, symbols, start, end, dividends_path):
    flows = []
    for row in fills:
        if row.get("symbol") not in symbols or row.get("side") in {"SPLIT", "GIFT"}:
            continue
        if row.get("side") not in {"BUY", "SELL", "SHORT", "SELL_SHORT", "BUY_BACK"}:
            return [], False
        amount = number(row.get("filled_quantity")) * number(row.get("filled_price")) * number(row.get("multiplier", 1))
        if row["side"] in {"BUY", "BUY_BACK"}:
            amount = -amount
        flows.append({"symbol": row["symbol"], "time": order_time(row).isoformat(),
            "amount": str(amount.quantize(Decimal(".01"), rounding=ROUND_HALF_UP))})
    if not symbols:
        return flows, True
    try:
        saved = json.loads(dividends_path.read_text(encoding="utf-8"))
        if saved["source"] != "desktop_cashflow" or saved["period_start"] > start.date().isoformat() or saved["as_of"] < end.date().isoformat():
            return [], False
        records = [r for r in saved["source_records"] if saved["period_start"] <= r["date"] <= saved["as_of"]]
        if sorted((r["date"], r["symbol"], r["amount"]) for r in records) != sorted((r["date"], r["symbol"], r["amount"]) for r in saved["records"]):
            return [], False
        for row in records:
            if row["symbol"] not in symbols:
                continue
            at = datetime.strptime(row["recorded_at"], "%Y/%m/%d %H:%M:%S HKT").replace(tzinfo=ZoneInfo("Asia/Hong_Kong"))
            amount = Decimal(row["amount"])
            if not amount.is_finite() or row["currency"] != "USD":
                return [], False
            if start <= at <= end:
                flows.append({"symbol": row["symbol"], "time": at.isoformat(), "amount": str(amount)})
    except (OSError, ValueError, KeyError, TypeError, InvalidOperation):
        return [], False
    return flows, True


def get_webull_stock_events(start, end, path):
    if not path.exists():
        return []
    events = json.loads(path.read_text(encoding="utf-8"))["events"]
    seen, result = set(), []
    for row in events:
        key, at = row.get("event_id"), order_time(row)
        if (not key or key in seen or row.get("side") != "GIFT"
                or row.get("source") != "monthly_statement"
                or row.get("currency") != "USD" or row.get("instrument_type") != "EQUITY"
                or not re.fullmatch(r"[A-Z][A-Z0-9.-]*", str(row.get("symbol", "")))
                or number(row.get("filled_quantity")) <= 0
                or row.get("filled_price") != "0" or at is None or at.utcoffset() is None):
            raise ValueError("Webull 赠股记录不完整或重复，请核对月结单")
        seen.add(key)
        if start <= at <= end:
            result.append(row)
    return result


def get_webull_cashflow_audit(start, end, ledger_path, flows_path, current_cash=None, last_trade_at=None):
    unavailable = {"verified": False, "reason": "Webull 入出金记录及期初美元现金尚未完整核对"}
    if not flows_path.exists():
        return unavailable
    try:
        saved = json.loads(flows_path.read_text(encoding="utf-8"))
        verified_at = datetime.fromisoformat(saved["verified_at"])
        if (verified_at.utcoffset() is None or current_cash is None
                or Decimal(str(current_cash)) != Decimal(saved["verified_cash_usd"])
                or (last_trade_at is not None and last_trade_at > verified_at)):
            return {"verified": False, "reason": "Webull 现金或成交已变化，需更新入出金核对记录"}
        if (date.fromisoformat(saved["coverage_start"]) > start.astimezone(US_TIME).date()
                or date.fromisoformat(saved["as_of"]) < end.astimezone(ZoneInfo("Asia/Hong_Kong")).date()
                or any(saved[key] for key in ("withdrawals", "currency_exchanges", "fund_transfers", "security_transfers_in", "security_transfers_out"))):
            return {"verified": False, "reason": "Webull 入出金记录需更新或存在待核对的转账"}
        flows, seen = [], set()
        for row in saved["external_flows"]:
            at, amount = datetime.fromisoformat(row["time"]), Decimal(row["amount"])
            key = (at, amount)
            if (at.utcoffset() is None or not amount.is_finite() or amount <= 0 or key in seen
                    or row["currency"] != "USD" or row["kind"] != "DEPOSIT" or row["status"] != "COMPLETED"):
                raise ValueError("Invalid deposit")
            seen.add(key)
            if start <= at <= end:
                flows.append({"time": at.isoformat(), "amount": str(amount)})
        unavailable = {"verified": False, "reason": "Webull 入出金已核对，所选区间的期初美元现金仍需月结单核实"}
        if not ledger_path.exists():
            return unavailable
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        if ledger["source"] != "monthly_statement":
            raise ValueError("Unverified statement")
        for month in ledger["months"]:
            first, last = datetime.fromisoformat(month["start"]), datetime.fromisoformat(month["end"])
            if first.utcoffset() is None or last.utcoffset() is None or last <= first:
                raise ValueError("Invalid statement range")
            if not first <= start < last:
                continue
            opening, closing = Decimal(month["opening_cash"]), Decimal(month["closing_cash"])
            entries = [(datetime.fromisoformat(row["time"]), Decimal(row["amount"])) for row in month["entries"]]
            if (not opening.is_finite() or not closing.is_finite()
                    or any(at.utcoffset() is None or not first <= at < last or not amount.is_finite() for at, amount in entries)
                    or abs(opening + sum((amount for _, amount in entries), Decimal(0)) - closing) > Decimal("0.005")):
                raise ValueError("Statement cash does not reconcile")
            opening += sum((amount for at, amount in entries if at < start), Decimal(0))
            return {"verified": True, "opening_cash": str(opening), "external_flows": flows,
                "external_flow_count": len(flows), "as_of": saved["as_of"],
                "reason": f"Webull 月结单现金已对账；入出金核对至 {saved['as_of']}"}
        return unavailable
    except (ValueError, KeyError, TypeError, InvalidOperation):
        return {"verified": False, "reason": "Webull 月结单现金或入出金记录未通过核对"}


def get_split_events(symbols, start, end, host, port, path):
    from futu import OpenQuoteContext, RET_OK

    events = []
    with ACTION_LOCK:
        cache = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        missing = sorted(symbol for symbol in symbols if cache.get(symbol, {}).get("as_of") != end.date().isoformat())
        if missing:
            context = OpenQuoteContext(host=host, port=port)
            try:
                for index, symbol in enumerate(missing):
                    if index:
                        time.sleep(1.05)
                    ret, data = context.get_rehab("US." + symbol)
                    if ret != RET_OK:
                        continue
                    actions = []
                    for row in data.to_dict("records"):
                        ratio = number(row.get("split_ratio"))
                        if ratio <= 0 or ratio == 1:
                            continue
                        effective = datetime.fromisoformat(str(row["ex_div_date"])[:10]).replace(tzinfo=US_TIME)
                        actions.append({"symbol": symbol, "side": "SPLIT", "share_factor": str(1 / ratio),
                            "filled_time_at": effective.astimezone(timezone.utc).isoformat()})
                    cache[symbol] = {"as_of": end.date().isoformat(), "events": actions}
                temporary = path.with_suffix(".tmp")
                temporary.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
                temporary.replace(path)
            finally:
                context.close()
        for symbol in symbols:
            events.extend(row for row in cache.get(symbol, {}).get("events", []) if start <= order_time(row) <= end)
    return events


def get_opening_prices(symbols, start, host, port, path):
    from futu import AuType, KLType, OpenQuoteContext, RET_OK

    day = start.astimezone(US_TIME).date()
    prices = {}
    with PRICE_LOCK:
        cache = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        saved = cache.setdefault(day.isoformat(), {})
        missing = sorted(set(symbols) - saved.keys())
        if missing:
            context = OpenQuoteContext(host=host, port=port)
            try:
                for index, symbol in enumerate(missing):
                    if index:
                        time.sleep(0.55)
                    ret, data, _ = context.request_history_kline(futu_quote_code(symbol),
                        start=(day - timedelta(days=14)).isoformat(), end=(day - timedelta(days=1)).isoformat(),
                        ktype=KLType.K_DAY, autype=AuType.NONE, max_count=20)
                    if ret != RET_OK:
                        continue
                    bars = [row for row in data.to_dict("records") if (day - timedelta(days=14)).isoformat() <= str(row.get("time_key", ""))[:10] < day.isoformat() and number(row.get("close")) > 0]
                    if bars:
                        saved[symbol] = str(number(max(bars, key=lambda row: row["time_key"])["close"]))
                temporary = path.with_suffix(".tmp")
                temporary.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
                temporary.replace(path)
            finally:
                context.close()
        prices.update({symbol: saved[symbol] for symbol in symbols if symbol in saved})
    return prices


def futu_fills(records):
    fills = []
    seen = set()
    for row in records:
        key = str(row["deal_id"])
        if key in seen or not str(row["code"]).startswith("US.") or row.get("status", "OK") != "OK" or row["trd_side"] not in {"BUY", "SELL", "SELL_SHORT", "BUY_BACK"}:
            continue
        seen.add(key)
        filled_at = datetime.fromisoformat(row["create_time"]).replace(tzinfo=US_TIME).astimezone(timezone.utc)
        fills.append({**futu_instrument(row["code"]), "side": row["trd_side"],
            "filled_quantity": str(row["qty"]), "filled_price": str(row["price"]),
            "filled_time_at": filled_at.isoformat()})
    return fills


def futu_dividends(records, symbols, today):
    amounts = defaultdict(lambda: Decimal(0))
    warnings = []
    seen = set()
    for row in records:
        if row.get("currency") != "USD" or str(row.get("settlement_date", ""))[:10] > today.isoformat():
            continue
        text = str(row.get("cashflow_remark", ""))
        kind = str(row.get("cashflow_type", ""))
        if not re.search(r"dividend|分红|分紅|股息|派息", text + " " + kind, re.I):
            continue
        key = str(row.get("cashflow_id"))
        if key in seen:
            continue
        seen.add(key)
        matches = re.findall(r"\(([A-Z][A-Z0-9.-]*)\)", text)
        if not matches:
            matches = [symbol for symbol in symbols if re.search(r"(?<![A-Z0-9.])" + re.escape(symbol) + r"(?![A-Z0-9.])", text)]
        if len(set(matches)) != 1:
            warnings.append("富途有分红流水无法识别股票，需核对账单")
            continue
        amounts[matches[0]] += number(row["cashflow_amount"])
    return dict(amounts), not warnings, list(dict.fromkeys(warnings))


def audit_futu_cashflows(records, fills, start):
    expected = defaultdict(list)
    stocks = defaultdict(lambda: Decimal(0))
    for row in fills:
        day = order_time(row).astimezone(US_TIME).date().isoformat()
        amount = number(row["filled_quantity"]) * number(row["filled_price"]) * number(row.get("multiplier", 1))
        amount *= 1 if row["side"] in {"SELL", "SELL_SHORT", "SHORT"} else -1
        if row.get("instrument_type") == "OPTION":
            expected[day].append(amount)
        else:
            stocks[day] += amount
    for day, amount in stocks.items():
        if amount:
            expected[day].append(amount)
    net = Decimal(0)
    seen = set()
    start_day = start.astimezone(US_TIME).date().isoformat()
    for row in records:
        if row.get("currency") != "USD":
            continue
        key = str(row.get("cashflow_id", ""))
        if not key:
            return {"verified": False, "reason": "富途流水缺少唯一编号，暂不能确认现金流完整性"}
        if key in seen:
            continue
        seen.add(key)
        day = str(row.get("clearing_date", ""))[:10]
        if day == start_day and start.astimezone(US_TIME).time() != datetime.min.time():
            return {"verified": False, "reason": "期初当天存在流水，但接口只提供日期，无法确认日内现金余额"}
        try:
            amount = Decimal(str(row.get("cashflow_amount")))
        except InvalidOperation:
            return {"verified": False, "reason": "富途流水金额无效"}
        if not amount.is_finite():
            return {"verified": False, "reason": "富途流水金额无效"}
        net += amount
        kind = str(row.get("cashflow_type", ""))
        remark = str(row.get("cashflow_remark", ""))
        if re.search(r"dividend|分红|分紅|股息|派息", kind + " " + remark, re.I):
            continue
        # OpenD labels trade settlements as Other; require a matching execution amount.
        candidates = expected[day]
        match = next((index for index, value in enumerate(candidates) if abs(value - amount) <= Decimal("0.01")), None)
        if kind not in {"其他", "其它", "Other", "Others"} or remark or match is None:
            return {"verified": False, "reason": f"富途 {day} 存在入出金或尚未匹配的美元流水，需补现金流节点净值"}
        candidates.pop(match)
    if any(expected.values()):
        return {"verified": False, "reason": "富途部分成交尚未匹配资金流水，暂不能确认现金流完整性"}
    return {"verified": True, "net_cash_change": str(net), "external_flow_count": 0,
        "reason": "逐日美元流水已与股票、期权成交及分红核对；区间无外部现金流"}


def get_futu_history(context, acc_id, trd_env, market, start, positions, cache_path, include_cashflows=False):
    from futu import RET_OK

    today = datetime.now(timezone.utc).date()
    start_day = start.astimezone(US_TIME).date()
    with HISTORY_LOCK:
        cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
        account = cache.setdefault(str(acc_id), {})
        fills = []
        day = start_day
        while day <= today:
            end = min(day + timedelta(days=359), today)
            ret, data = context.history_deal_list_query(start=day.isoformat(), end=end.isoformat(),
                trd_env=trd_env, acc_id=acc_id, deal_market=market)
            if ret != RET_OK:
                raise RuntimeError(f"富途历史成交查询失败：{data}")
            fills.extend(futu_fills(data.to_dict("records")))
            day = end + timedelta(days=1)
        period_fills = [row for row in fills if order_time(row) >= start]
        prefix = [row for row in fills if order_time(row) < start]
        saved = account.get("baseline", {})
        if saved.get("start") == start.isoformat() and saved.get("scope") == "stocks-options-v1":
            opening = saved["positions"]
        else:
            end = start_day - timedelta(days=1)
            while True:
                begin = max(date(2000, 1, 1), end - timedelta(days=359))
                ret, data = context.history_deal_list_query(start=begin.isoformat(), end=end.isoformat(),
                    trd_env=trd_env, acc_id=acc_id, deal_market=market)
                if ret != RET_OK:
                    raise RuntimeError(f"富途期初成本查询失败：{data}")
                prefix = futu_fills(data.to_dict("records")) + prefix
                _, book, stats = replay_fills([], prefix + period_fills)
                live = combine_positions(positions)
                matched = (not any(row["unmatched_sell"] for row in stats.values()) and all(
                    abs(book.get(symbol, {}).get("quantity", Decimal(0)) - number(live.get(symbol, {}).get("quantity"))) <= Decimal("0.00001")
                    for symbol in set(book) | set(live)
                    if symbol in live or book[symbol].get("instrument_type") != "OPTION"))
                if matched or begin == date(2000, 1, 1):
                    break
                end = begin - timedelta(days=1)
                time.sleep(3.1)
            if not matched:
                raise RuntimeError("富途历史成交无法完整还原期初持仓，请核对转仓、拆股及历史账单")
            opening = opening_positions_at([], prefix, start)
            if matched:
                account["baseline"] = {"start": start.isoformat(), "positions": opening, "scope": "stocks-options-v1"}
        days = account.setdefault("cash_days", {})
        day = start_day
        last_call = 0
        while day <= today:
            key = day.isoformat()
            cached = days.get(key)
            refresh_after = 300 if day >= today - timedelta(days=3) else 7 * 86400
            if cached is None or time.time() - cached["fetched_at"] > refresh_after:
                # OpenD permits 20 cash-flow queries per 30 seconds per account.
                time.sleep(max(0, 1.55 - (time.monotonic() - last_call)))
                ret, data = context.get_acc_cash_flow(clearing_date=key, trd_env=trd_env, acc_id=acc_id)
                last_call = time.monotonic()
                if ret != RET_OK:
                    raise RuntimeError(f"富途 {key} 分红流水查询失败：{data}")
                days[key] = {"fetched_at": time.time(), "records": data.to_dict("records")}
                # Save each completed day so interrupted first-time syncs can resume.
                temporary = cache_path.with_suffix(".tmp")
                temporary.write_text(json.dumps(cache, ensure_ascii=False, default=str), encoding="utf-8")
                temporary.replace(cache_path)
            day += timedelta(days=1)
        records = [row for key, item in days.items() if start_day.isoformat() <= key <= today.isoformat() for row in item["records"]]
        symbols = {row["symbol"] for row in opening + positions + period_fills}
        dividends, complete, warnings = futu_dividends(records, symbols, today)
        temporary = cache_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(cache, ensure_ascii=False, default=str), encoding="utf-8")
        temporary.replace(cache_path)
        result = (opening, period_fills, dividends, complete, warnings)
        return (*result, audit_futu_cashflows(records, period_fills, start)) if include_cashflows else result


def get_webull_dividends(start, end, import_path):
    if import_path.exists():
        saved = json.loads(import_path.read_text(encoding="utf-8"))
        amounts = defaultdict(lambda: Decimal(0))
        for row in saved["records"]:
            if start.date().isoformat() <= row["date"] <= end.date().isoformat():
                amounts[row["symbol"]] += number(row["amount"])
        complete = saved["period_start"] <= start.date().isoformat() and saved["as_of"] >= end.date().isoformat()
        source = "Webull 分红已从客户端资金流水核对，含预扣税及代收费用" if saved.get("source") == "desktop_cashflow" else "Webull 分红来自导入账单"
        return dict(amounts), complete, [f"{source}，覆盖至 {saved['as_of']}" + ("；请补齐统计区间账单" if not complete else "")]
    # The HK cash-activity endpoint returned 404; import actual payouts, never estimate them.
    return {}, False, ["Webull 香港分红流水接口暂不可用，请导入该统计区间的美元净分红账单；分红及含分红总盈亏待补齐"]


def import_webull_dividends(text, start_day, end_day, path):
    records = []
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if not {"date", "symbol", "amount", "currency"}.issubset(reader.fieldnames or []):
        raise ValueError("CSV 表头必须含 date,symbol,amount,currency；amount 为美元税后净分红，税费可另列负数行")
    start_day, end_day = date.fromisoformat(start_day), date.fromisoformat(end_day)
    if start_day > end_day or end_day > datetime.now(timezone.utc).date():
        raise ValueError("账单覆盖日期无效")
    for index, row in enumerate(reader, 2):
        try:
            paid = date.fromisoformat(row["date"].strip())
            symbol = row["symbol"].strip().upper().removeprefix("US.")
            amount = Decimal(row["amount"].strip().replace(",", "").replace("$", ""))
            if not amount.is_finite() or not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", symbol) or row["currency"].strip().upper() != "USD" or not start_day <= paid <= end_day:
                raise ValueError()
        except (ValueError, InvalidOperation, AttributeError):
            raise ValueError(f"CSV 第 {index} 行无效：请检查日期、股票代码、净分红金额和 USD 币种") from None
        records.append({"date": paid.isoformat(), "symbol": symbol, "amount": str(amount)})
    payload = {"period_start": start_day.isoformat(), "as_of": end_day.isoformat(), "records": records}
    with IMPORT_LOCK:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)
    return {"imported": len(records), "as_of": payload["as_of"]}
