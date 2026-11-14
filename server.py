import configparser
import hmac
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from portfolio_analytics import analytics_window, calculate_portfolio_analytics, combine_positions, exclude_analytics_symbols, futu_instrument, instrument_fields, merge_portfolio_analytics, number, opening_positions_at, option_contract, order_time, replay_fills, value_period_analytics
from broker_history import get_futu_history, get_opening_prices, get_split_events, get_webull_cashflow_audit, get_webull_dividends, get_webull_scope_cashflows, get_webull_stock_events, import_webull_dividends

from webull.core.request import ApiRequest
from webull.core.client import ApiClient
from webull.core.exception.exceptions import ClientException, ServerException
from webull.core.http.initializer.token.token_manager import TokenManager
from webull.core.http.initializer.token.token_operation import TokenOperation
from webull.trade.trade_client import TradeClient
from webull.trade.request.v2.get_account_balance_request import AccountBalanceRequest


ROOT = Path(__file__).resolve().parent
config = configparser.ConfigParser()
config.read([ROOT / ".webull.ini", ROOT / ".futu.ini", ROOT / ".portfolio.ini"], encoding="utf-8")
trade_client = None
trade_client_lock = threading.Lock()
futu_opend_process = None
futu_opend_lock = threading.Lock()
POSITIONS_CACHE = ROOT / ".webull-positions.json"
COST_BASELINE = ROOT / ".webull-cost-basis.json"
FUTU_CACHE = ROOT / ".futu-positions.json"
FUTU_HISTORY = ROOT / ".futu-history.json"
WEBULL_DIVIDENDS = ROOT / ".webull-dividends.json"
WEBULL_STOCK_EVENTS = ROOT / ".webull-stock-events.json"
WEBULL_CASH_LEDGER = ROOT / ".webull-cash-ledger.json"
WEBULL_EXTERNAL_FLOWS = ROOT / ".webull-external-cashflows.json"
WEBULL_ORDER_HISTORY = ROOT / ".webull-order-history.json"
WEBULL_HISTORY_LOCK = threading.Lock()
ANALYTICS_HISTORY_START = datetime.fromisoformat("2026-01-01T00:00:00-05:00").astimezone(timezone.utc)
OPENING_PRICES = ROOT / ".opening-prices.json"
CORPORATE_ACTIONS = ROOT / ".corporate-actions.json"
WEBULL_VERIFICATION_MESSAGE = "请打开手机 Webull App 完成 API 授权验证；本页会自动检查，验证通过后继续同步。"


class WebullVerificationRequired(RuntimeError):
    pass


class FutuVerificationRequired(RuntimeError):
    pass


LOGIN_PAGE = """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>持仓地图</title><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#101827;color:#e5e7eb;font:16px system-ui}form{width:min(320px,calc(100vw - 48px));padding:32px;background:#1f2937;border-radius:16px}input,button{box-sizing:border-box;width:100%;padding:12px;margin-top:12px;border-radius:8px;border:0}button{background:#f59e0b;font-weight:700;cursor:pointer}.error{color:#fca5a5}</style>
<form method="post" action="/login"><h1>持仓地图</h1><p>请输入访问密码</p>{error}<input name="password" type="password" autocomplete="current-password" autofocus required><button type="submit">进入</button></form></html>"""


def access_setting(environment_name, config_name):
    return os.environ.get(environment_name) or config.get("access", config_name, fallback="")


def view_password():
    return access_setting("PORTFOLIO_VIEW_PASSWORD", "view_password")


def session_token(password):
    return hmac.new(password.encode(), b"portfolio-view", "sha256").hexdigest()


def get_trade_client():
    global trade_client
    with trade_client_lock:
        if trade_client:
            active_token = trade_client.account_v2.client.get_token()
            if not active_token:
                return trade_client
            try:
                saved = (ROOT / ".webull-token" / "token.txt").read_text(encoding="utf-8").splitlines()
                if (saved[0] == active_token and saved[2] == "NORMAL"
                        and int(saved[1]) > (time.time() + 60) * 1000):
                    return trade_client
            except (OSError, ValueError, IndexError):
                pass
            trade_client = None

        app_key = os.environ.get("WEBULL_APP_KEY") or config.get("webull", "app_key", fallback="")
        app_secret = os.environ.get("WEBULL_APP_SECRET") or config.get("webull", "app_secret", fallback="")
        if not app_key or not app_secret:
            raise RuntimeError("请在 .webull.ini 中设置 APP Key 和 APP Secret")

        client = ApiClient(
            app_key, app_secret, "hk", connect_timeout=5, timeout=15,
            token_check_duration_seconds=1, token_check_interval_seconds=1,
        )
        client.set_token_dir(str(ROOT / ".webull-token"))
        manager = TokenManager(client.get_token_dir())
        saved_token = manager.load_token_from_local()
        if saved_token and saved_token.status == "PENDING" and saved_token.expires > time.time() * 1000:
            response = TokenOperation(client).check_token(saved_token.token)
            response.raise_for_status()
            checked = response.json()
            if checked.get("status") == "PENDING":
                raise WebullVerificationRequired(WEBULL_VERIFICATION_MESSAGE)
            if checked.get("status") == "NORMAL":
                manager.save_token_to_local(checked)
        try:
            trade_client = TradeClient(client)
        except ClientException as error:
            if error.get_error_code() in {"ERROR_INIT_TOKEN", "ERROR_CHECK_TOKEN"}:
                raise WebullVerificationRequired(WEBULL_VERIFICATION_MESSAGE) from error
            raise
        return trade_client


def webull_option(row):
    legs = row.get("legs", [])
    if len(legs) != 1 or row.get("option_strategy", "SINGLE") != "SINGLE":
        raise ValueError("Webull 多腿期权需要逐腿核对，暂不能完整计算")
    leg = legs[0]
    if leg.get("option_contract_deliverable") is not None and number(leg["option_contract_deliverable"]) != number(leg.get("option_contract_multiplier")):
        raise ValueError("Webull 调整期权需要核对实际交割物，暂不能完整计算")
    return option_contract(leg.get("symbol") or row.get("symbol"), leg.get("option_expire_date"),
        leg.get("option_exercise_price", leg.get("strike_price")), leg.get("option_type"), leg.get("option_contract_multiplier"))


def normalize_positions(accounts, include_options=False):
    positions = []
    for item in accounts:
        for position in item["positions"]:
            kind = position.get("instrument_type", "EQUITY")
            if kind != "EQUITY" and not (include_options and kind == "OPTION"):
                continue
            metadata = webull_option(position) if kind == "OPTION" else {"symbol": position.get("symbol", "").upper(), "instrument_type": "EQUITY", "multiplier": "1"}
            quantity = Decimal(position.get("quantity", "0"))
            last_price = Decimal(position.get("last_price", "0"))
            positions.append({
                **metadata,
                "quantity": str(quantity),
                "cost_price": position.get("cost_price", "0"),
                "last_price": str(last_price),
                "market_value": str(quantity * last_price * number(metadata["multiplier"])),
                "currency": position.get("currency", ""),
                "unrealized_profit_loss": position.get("unrealized_profit_loss", "0"),
            })
    return positions


def get_futu_portfolio_snapshot():
    text = (ROOT / "futu.md").read_text(encoding="utf-8")
    positions = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) != 4 or parts[0] in {"代码", "现金金额：$752.21"}:
            continue
        try:
            symbol, quantity, last_price, cost_price = parts
            positions.append({
                "symbol": symbol.upper(),
                "quantity": str(Decimal(quantity)),
                "last_price": str(Decimal(last_price)),
                "cost_price": str(Decimal(cost_price)),
            })
        except Exception:
            continue

    cash = re.search(r"现金金额：\s*\$([0-9,.]+)", text)
    return positions, str(Decimal(cash.group(1).replace(",", "")) if cash else Decimal("0"))


def get_futu_setting(environment_name, config_name, fallback=""):
    return os.environ.get(environment_name) or config.get("futu", config_name, fallback=fallback)


def get_futu_cached_portfolio():
    if FUTU_CACHE.exists():
        cached = json.loads(FUTU_CACHE.read_text(encoding="utf-8"))
        return cached.get("positions", []), str(cached.get("cash_usd", "0"))
    return get_futu_portfolio_snapshot()


def start_futu_opend(host):
    global futu_opend_process
    if os.name != "nt" or host not in {"127.0.0.1", "localhost"} or not os.environ.get("APPDATA"):
        return False
    executable = Path(os.environ["APPDATA"]) / "Futu_OpenD" / "Futu_OpenD.exe"
    if not executable.is_file():
        return False
    with futu_opend_lock:
        if futu_opend_process is None or futu_opend_process.poll() is not None:
            futu_opend_process = subprocess.Popen([str(executable)], cwd=executable.parent)
    return True


def get_futu_portfolio_live(analytics_start=None):
    try:
        from futu import (
            Currency,
            OpenSecTradeContext,
            RET_OK,
            SecurityFirm,
            TrdEnv,
            TrdMarket,
        )
    except ImportError as error:
        raise RuntimeError("futu-api is not installed; run pip install -r requirements.txt") from error

    host = get_futu_setting("FUTU_HOST", "host", "127.0.0.1")
    port = int(get_futu_setting("FUTU_PORT", "port", "11111"))
    market_name = get_futu_setting("FUTU_MARKET", "market", "US").upper()
    firm_name = get_futu_setting("FUTU_SECURITY_FIRM", "security_firm", "FUTUSECURITIES").upper()
    env_name = get_futu_setting("FUTU_TRD_ENV", "trd_env", "REAL").upper()
    currency_name = get_futu_setting("FUTU_CURRENCY", "currency", "USD").upper()
    configured_acc_id = get_futu_setting("FUTU_ACC_ID", "acc_id", "").strip()

    try:
        with socket.create_connection((host, port), timeout=0.5):
            pass
    except OSError as error:
        if start_futu_opend(host):
            raise FutuVerificationRequired("已打开 FutuOpenD，请在窗口中登录并完成验证；本页会自动继续同步富途持仓。") from error
        raise RuntimeError("请先启动 FutuOpenD 并登录富途账户，再次同步即可更新富途持仓。") from error

    try:
        market = getattr(TrdMarket, market_name)
        security_firm = getattr(SecurityFirm, firm_name)
        trd_env = getattr(TrdEnv, env_name)
        currency = getattr(Currency, currency_name)
    except AttributeError as error:
        raise RuntimeError(f"Invalid Futu setting: {error}") from error

    context = OpenSecTradeContext(
        filter_trdmarket=market,
        host=host,
        port=port,
        security_firm=security_firm,
    )
    try:
        ret, accounts = context.get_acc_list()
        if ret != RET_OK:
            if any(word in str(accounts).lower() for word in ("login", "log in", "登录", "登錄")):
                raise FutuVerificationRequired("请在 FutuOpenD 完成登录验证；本页会自动继续同步富途持仓。")
            raise RuntimeError(f"Futu account query failed: {accounts}")

        accounts = accounts[accounts["trd_env"] == trd_env]
        if configured_acc_id:
            accounts = accounts[accounts["acc_id"] == int(configured_acc_id)]
        if accounts.empty:
            raise RuntimeError("No matching Futu securities account was found")

        merged = {}
        cash_usd = Decimal("0")
        account_ids = []
        analytics = []
        for _, account in accounts.iterrows():
            acc_id = int(account["acc_id"])
            account_ids.append(acc_id)

            ret, positions = context.position_list_query(
                trd_env=trd_env,
                acc_id=acc_id,
                refresh_cache=True,
                position_market=market,
                currency=currency,
            )
            if ret != RET_OK:
                raise RuntimeError(f"Futu position query failed: {positions}")

            account_positions = []
            for _, row in positions.iterrows():
                quantity = number(row.get("qty"))
                if not quantity:
                    continue
                metadata = futu_instrument(row.get("code"))
                symbol = metadata["symbol"]
                multiplier = number(metadata["multiplier"])
                if str(row.get("position_side", "")).upper() == "SHORT":
                    quantity = -abs(quantity)
                cost_price = number(row.get("average_cost") if row.get("average_cost") is not None else row.get("cost_price"))
                last_price = number(row.get("nominal_price"))
                market_value = number(row.get("market_val")) if row.get("market_val") is not None else quantity * last_price * multiplier
                market_value = -abs(market_value) if quantity < 0 else abs(market_value)
                item = merged.setdefault(symbol, {
                    **metadata,
                    "quantity": Decimal("0"),
                    "cost_value": Decimal("0"),
                    "market_value": Decimal("0"),
                    "unrealized_profit_loss": Decimal("0"),
                    "currency": str(row.get("currency") or currency_name),
                })
                item["quantity"] += quantity
                item["cost_value"] += quantity * cost_price * multiplier
                item["market_value"] += market_value
                unrealized = number(row.get("unrealized_pl")) if row.get("unrealized_pl") is not None else market_value - quantity * cost_price * multiplier
                item["unrealized_profit_loss"] += unrealized
                account_positions.append({**metadata, "quantity": str(quantity),
                    "cost_price": str(cost_price), "last_price": str(last_price), "market_value": str(market_value),
                    "unrealized_profit_loss": str(unrealized)})

            ret, account_info = context.accinfo_query(
                trd_env=trd_env,
                acc_id=acc_id,
                refresh_cache=True,
                currency=currency,
            )
            if ret != RET_OK:
                raise RuntimeError(f"Futu asset query failed: {account_info}")
            cash_field = "us_cash" if currency_name == "USD" else "cash"
            if account_info.empty or account_info.iloc[0].get(cash_field) is None:
                raise RuntimeError("富途未返回所选币种现金，无法计算账户资产")
            cash = Decimal(str(account_info.iloc[0][cash_field]))
            if not cash.is_finite():
                raise RuntimeError("富途返回的现金余额无效，无法计算账户资产")
            cash_usd += cash
            if analytics_start is not None:
                opening, fills, dividends, complete, warnings, cashflow = get_futu_history(
                    context, acc_id, trd_env, market, analytics_start, account_positions, FUTU_HISTORY, include_cashflows=True)
                result = calculate_portfolio_analytics(opening, account_positions, fills, cash, dividends, complete)
                result.update({"broker": "Futu", "filled_orders": len(fills), "warnings": warnings, "cashflow_audit": cashflow})
                analytics.append(result)

        normalized = []
        for item in merged.values():
            quantity = item["quantity"]
            market_value = item["market_value"]
            normalized.append({
                "symbol": item["symbol"], **instrument_fields(item),
                "quantity": str(quantity),
                "cost_price": str(item["cost_value"] / quantity / number(item["multiplier"]) if quantity else Decimal("0")),
                "last_price": str(market_value / quantity / number(item["multiplier"]) if quantity else Decimal("0")),
                "market_value": str(market_value),
                "currency": item["currency"],
                "unrealized_profit_loss": str(item["unrealized_profit_loss"]),
            })
        normalized.sort(key=lambda item: item["symbol"])
        if analytics_start is not None:
            return normalized, str(cash_usd), account_ids, analytics
        return normalized, str(cash_usd), account_ids
    finally:
        context.close()


def get_futu_portfolio():
    try:
        positions, cash_usd, account_ids = get_futu_portfolio_live()
        FUTU_CACHE.write_text(json.dumps({
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "positions": positions,
            "cash_usd": cash_usd,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        return positions, cash_usd, {
            "futu_source": "live",
            "futu_sync_state": "ready",
            "futu_account_ids": account_ids,
        }
    except Exception as error:
        positions, cash_usd = get_futu_cached_portfolio()
        return positions, cash_usd, {
            "futu_source": "snapshot",
            "futu_sync_state": "awaiting_futu" if isinstance(error, FutuVerificationRequired) else "failed",
            "futu_warning": str(error),
        }


def cash_balance_usd(balance):
    if isinstance(balance, list):
        return sum((cash_balance_usd(item) for item in balance), Decimal("0"))
    if not isinstance(balance, dict):
        return Decimal("0")

    if str(balance.get("currency", "")).upper() == "USD":
        try:
            return Decimal(str(balance.get("cash_balance", "0")))
        except Exception:
            return Decimal("0")

    for value in balance.values():
        if isinstance(value, list):
            matches = [
                item for item in value
                if isinstance(item, dict) and str(item.get("currency", "")).upper() == "USD"
            ]
            if matches:
                return sum((cash_balance_usd(item) for item in matches), Decimal("0"))
        if isinstance(value, dict):
            cash = cash_balance_usd(value)
            if cash:
                return cash
    return Decimal("0")


def ensure_cost_baseline():
    if not COST_BASELINE.exists():
        if not POSITIONS_CACHE.exists():
            raise RuntimeError("没有可用的历史持仓快照，请先同步一次持仓")
        cached = json.loads(POSITIONS_CACHE.read_text(encoding="utf-8"))
        baseline = {
            "snapshot_at": datetime.fromtimestamp(
                POSITIONS_CACHE.stat().st_mtime, timezone.utc
            ).isoformat(),
            "positions": cached.get("positions", []),
        }
        try:
            with COST_BASELINE.open("x", encoding="utf-8") as file:
                json.dump(baseline, file, ensure_ascii=False, indent=2)
        except FileExistsError:
            pass
    return json.loads(COST_BASELINE.read_text(encoding="utf-8"))


def get_order_groups(trade, account_id, start_date, end_date):
    request_count = 0

    def fetch_range(day, end):
        nonlocal request_count
        groups = []
        cursor = None
        seen = set()
        while True:
            if request_count:
                time.sleep(1.05)
            request = ApiRequest("/trading/orders/historical-orders/list", version="v3", method="GET", query_params={})
            for key, value in {
                "account_id": account_id,
                "start_time": day.isoformat() + "T00:00:00.000Z",
                "end_time": end.isoformat() + "T23:59:59.999Z",
            }.items():
                request.add_query_param(key, value)
            if cursor:
                request.add_query_param("pagination_key", cursor)
            try:
                response = trade.account_v2.client.get_response(request)
            except ServerException as error:
                # Some HK pages issue a cursor that the next request rejects; smaller date ranges avoid it.
                if cursor and error.get_http_status() == 417 and "last_client_order_id" in str(error) and day < end:
                    middle = day + (end - day) // 2
                    return fetch_range(day, middle) + fetch_range(middle + timedelta(days=1), end)
                raise
            request_count += 1
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                raise RuntimeError("Webull 历史成交响应格式异常，无法确认盈亏完整性")
            page = payload["data"]
            groups.extend(page)
            cursor = payload.get("pagination_key")
            if not cursor:
                # HK can return 100 groups without a next-page token; split rather than truncate.
                if len(page) >= 100:
                    if day == end:
                        raise RuntimeError(f"Webull {day} 订单达到接口上限且没有分页标记，盈亏需核对账单")
                    middle = day + (end - day) // 2
                    return fetch_range(day, middle) + fetch_range(middle + timedelta(days=1), end)
                return groups
            if cursor in seen:
                raise RuntimeError("Webull 历史成交分页未继续，无法确认盈亏完整性")
            seen.add(cursor)

    groups = []
    day = start_date
    while day <= end_date:
        end = min(day + timedelta(days=29), end_date)
        groups.extend(fetch_range(day, end))
        day = end + timedelta(days=1)
    return groups


def webull_fills(groups, start, end=None):
    seen, fills = set(), []
    for group in groups:
        for order in group.get("orders", []):
            key = order.get("order_id") or order.get("client_order_id")
            filled_at = order_time(order)
            if key in seen or not filled_at or filled_at < start or (end is not None and filled_at >= end):
                continue
            seen.add(key)
            if (number(order.get("filled_quantity")) > 0 and order.get("instrument_type", "EQUITY") in {"EQUITY", "OPTION"}
                    and order.get("currency", "USD") == "USD"
                    and re.fullmatch(r"[A-Z][A-Z0-9.-]*", str(order.get("symbol", "")).upper())):
                fills.append({**order, **webull_option(order)} if order.get("instrument_type") == "OPTION" else order)
    return fills


def get_webull_earlier_fills(trade, account_id, baseline, excluded_symbols=()):
    anchor = datetime.fromisoformat(baseline["snapshot_at"]).astimezone(timezone.utc)
    start = ANALYTICS_HISTORY_START
    with WEBULL_HISTORY_LOCK:
        saved = json.loads(WEBULL_ORDER_HISTORY.read_text(encoding="utf-8")) if WEBULL_ORDER_HISTORY.exists() else {}
        identity = {"account_id": account_id, "start": start.isoformat(), "end": anchor.isoformat()}
        cached = all(saved.get(key) == value for key, value in identity.items())
        groups = saved["groups"] if cached else get_order_groups(trade, account_id, start.date(), anchor.date())
        fills = webull_fills(groups, start, anchor)
        events = get_webull_stock_events(start, anchor, WEBULL_STOCK_EVENTS)
        # Keep the July snapshot as an independent check, rather than relabeling it as January.
        positions = [row for row in baseline.get("positions", []) if row.get("currency", "USD") == "USD"]
        check = calculate_portfolio_analytics([], positions, fills + events)
        missing = [row["symbol"] for row in check["rows"] if not row["reconciled"] and row["symbol"] not in excluded_symbols]
        if missing:
            raise RuntimeError("Webull 年初以来成交尚不能还原原有持仓快照，全年盈亏待核对：" + "、".join(missing))
        if not cached:
            temporary = WEBULL_ORDER_HISTORY.with_suffix(".tmp")
            temporary.write_text(json.dumps({**identity, "groups": groups}, ensure_ascii=False), encoding="utf-8")
            temporary.replace(WEBULL_ORDER_HISTORY)
    return fills


def get_webull_analytics(baseline, start=None, excluded_symbols=()):
    live = get_webull_positions()
    if live.get("sync_state") == "awaiting_webull":
        return live
    if live.get("warning"):
        raise RuntimeError(live["warning"])
    accounts = [item for item in live["accounts"] if "FUTURES" not in item["account"].get("account_class", "")]
    if len(accounts) != 1:
        raise RuntimeError("当前历史成本快照只支持一个 Webull 股票账户，请核对账户范围")
    account = accounts[0]

    snapshot_at = datetime.fromisoformat(baseline["snapshot_at"]).astimezone(timezone.utc)
    start = start or snapshot_at
    trade = get_trade_client()
    account_id = account["account"].get("account_id") or account["account"].get("accountId")
    groups = get_order_groups(
        trade, account_id,
        snapshot_at.date(),
        datetime.now(timezone.utc).date(),
    )
    fills = webull_fills(groups, snapshot_at)
    opening = [row for row in baseline.get("positions", []) if row.get("currency", "USD") == "USD"]
    history_at = snapshot_at
    if start < snapshot_at:
        fills = get_webull_earlier_fills(trade, account_id, baseline, excluded_symbols) + fills
        opening = []
        history_at = ANALYTICS_HISTORY_START
    current = [row for row in live.get("positions", []) if row.get("currency", "USD") == "USD"]
    gifts = get_webull_stock_events(history_at, datetime.now(timezone.utc), WEBULL_STOCK_EVENTS)
    fills.extend(gifts)
    _, book, _ = replay_fills(opening, fills)
    positions = combine_positions(current)
    mismatched = {symbol for symbol in set(book) | set(positions)
        if (book.get(symbol, {}).get("instrument_type") != "OPTION"
            and abs(number(book.get(symbol, {}).get("quantity")) - number(positions.get(symbol, {}).get("quantity"))) > Decimal("0.00001"))}
    action_warnings = []
    included_gifts = {row["symbol"] for row in gifts if row["symbol"] not in excluded_symbols}
    if included_gifts:
        action_warnings.append("已计入月结单核实的零成本赠股，未增加买入资金：" + "、".join(sorted(included_gifts)))
    if mismatched:
        try:
            actions = get_split_events(mismatched, history_at, datetime.now(timezone.utc),
                get_futu_setting("FUTU_HOST", "host", "127.0.0.1"), int(get_futu_setting("FUTU_PORT", "port", "11111")), CORPORATE_ACTIONS)
            fills.extend(actions)
            if actions:
                action_warnings.append("已按富途公司行动记录调整拆股股数及每股成本：" + "、".join(sorted({row["symbol"] for row in actions})))
        except Exception:
            action_warnings.append("拆股记录暂未取得，数量差异仍需核对")
    if start > history_at:
        opening = opening_positions_at(opening, fills, start)
    fills = [row for row in fills if order_time(row) >= start]
    dividends, complete, warnings = get_webull_dividends(start, datetime.now(timezone.utc), WEBULL_DIVIDENDS)
    scope_flows, scope_complete = get_webull_scope_cashflows(fills, excluded_symbols, start, datetime.now(timezone.utc), WEBULL_DIVIDENDS)
    result = calculate_portfolio_analytics(
        opening,
        current, fills,
        live.get("webull_cash_usd", "0"), dividends, complete,
    )
    result.update({
        "as_of": datetime.now(timezone.utc).isoformat(),
        "period_start": start.isoformat(),
        "filled_orders": sum(row.get("side") not in {"SPLIT", "GIFT"} and row.get("symbol") not in excluded_symbols for row in fills),
        "fees_included": False,
        "broker": "Webull",
        "warnings": warnings + action_warnings,
        "scope_cashflows": scope_flows, "scope_cashflows_complete": scope_complete,
        "cashflow_audit": get_webull_cashflow_audit(start, datetime.now(timezone.utc), WEBULL_CASH_LEDGER,
            WEBULL_EXTERNAL_FLOWS, live.get("webull_cash_usd"),
            max((order_time(row) for row in fills if row.get("side") not in {"SPLIT", "GIFT"}), default=None)),
    })
    return result


def get_futu_analytics(start):
    if get_futu_setting("FUTU_MARKET", "market", "US").upper() != "US" or get_futu_setting("FUTU_CURRENCY", "currency", "USD").upper() != "USD":
        raise RuntimeError("合并盈亏目前仅统计美股，请将富途市场和币种设为 US / USD")
    try:
        _, _, _, results = get_futu_portfolio_live(start)
        return results
    except FutuVerificationRequired as error:
        return {"futu_sync_state": "awaiting_futu", "futu_source": "snapshot", "futu_warning": str(error)}


def get_portfolio_analytics(period="all", _weighted_start=None):
    excluded = {symbol.strip().upper() for symbol in config.get("analytics", "excluded_symbols", fallback="").split(",") if symbol.strip()}
    if any(not re.fullmatch(r"[A-Z][A-Z0-9.-]*", symbol) for symbol in excluded):
        raise ValueError("盈亏统计排除代码格式不正确")
    baseline = ensure_cost_baseline()
    history_start = ANALYTICS_HISTORY_START
    window = analytics_window(period, datetime.now(timezone.utc), history_start)
    start = datetime.fromisoformat(window["period_start"])
    if _weighted_start is not None:
        start = _weighted_start
        window["period_start"] = start.isoformat()
    with ThreadPoolExecutor(max_workers=2) as executor:
        webull_job = executor.submit(get_webull_analytics, baseline, start, excluded)
        futu_job = executor.submit(get_futu_analytics, start)
        webull, futu = webull_job.result(), futu_job.result()
    if webull.get("sync_state") == "awaiting_webull" or isinstance(futu, dict):
        return {**webull, **(futu if isinstance(futu, dict) else {"futu_sync_state": "ready", "futu_source": "live"})}
    sources = [exclude_analytics_symbols(item, excluded) for item in [webull, *futu]]
    symbols = {row["symbol"] for item in sources for row in item["rows"] if number(row["opening_quantity"])}
    price_warnings = []
    try:
        prices = get_opening_prices(symbols, start, get_futu_setting("FUTU_HOST", "host", "127.0.0.1"),
            int(get_futu_setting("FUTU_PORT", "port", "11111")), OPENING_PRICES) if symbols else {}
    except Exception:
        prices = {}
    if symbols - prices.keys():
        price_warnings.append("缺少期初历史价格：" + "、".join(sorted(symbols - prices.keys())) + "；对应区间总盈亏待补齐")
    as_of = datetime.now(timezone.utc).isoformat()
    estimate_time = config.getboolean("analytics", "estimate_time_weighted", fallback=False)
    sources = [value_period_analytics({**item, "period_start": start.isoformat(), "as_of": as_of,
        "estimate_time_weighted": estimate_time,
        "monthly_contribution_usd": config.get("analytics", "monthly_contribution_usd", fallback=None) if item["broker"] == "Webull" else None}, prices) for item in sources]
    result = merge_portfolio_analytics(sources)
    result.update({**window, "as_of": datetime.now(timezone.utc).isoformat(),
        "filled_orders": sum(item["filled_orders"] for item in sources), "fees_included": False,
        "known_dividends": str(sum((number(item["total_dividends"]) for item in sources), Decimal(0))),
        "broker_dividends": {broker: (str(sum(number(item["total_dividends"]) for item in sources if item["broker"] == broker))
            if all(item["total_dividends"] is not None for item in sources if item["broker"] == broker) else None) for broker in ("Webull", "Futu")},
        "brokers": ["Webull", "Futu"], "excluded_symbols": sorted(excluded),
        "warnings": price_warnings + list(dict.fromkeys(warning for item in sources for warning in item.get("warnings", [])))})
    if (_weighted_start is None and WEBULL_CASH_LEDGER.exists() and any(reason in webull.get("cashflow_audit", {}).get("reason", "")
            for reason in ("期初美元现金仍需", "入出金记录需更新"))):
        ledger = json.loads(WEBULL_CASH_LEDGER.read_text(encoding="utf-8"))
        first_cash = min((datetime.fromisoformat(month["start"]) for month in ledger.get("months", [])), default=start)
        if start < first_cash < datetime.fromisoformat(as_of):
            try:
                weighted = get_portfolio_analytics(period, _weighted_start=first_cash)
            except Exception:
                weighted = {}
            if "return_methods" not in weighted:
                result["warnings"].append("已保留所选区间盈亏；较短区间的加权收益暂未取得，请稍后重试")
                return result
            for method in ("money_weighted", "time_weighted"):
                value = dict(weighted["return_methods"][method])
                value.update(period_start=first_cash.isoformat(), coverage_limited=True)
                value["reason"] = f"实际加权区间自 {first_cash.date().isoformat()} 起；更早期初现金未核实。" + value["reason"]
                result["return_methods"][method] = value
            result["broker_return_methods"] = weighted["broker_return_methods"]
            for methods in result["broker_return_methods"].values():
                for method in ("money_weighted", "time_weighted"):
                    methods[method]["reason"] = f"实际加权区间自 {first_cash.date().isoformat()} 起。" + methods[method]["reason"]
    return result


def get_webull_positions():
    global trade_client
    cache_path = POSITIONS_CACHE
    if cache_path.exists():
        ensure_cost_baseline()
    try:
        trade = get_trade_client()
        accounts_response = trade.account_v2.get_account_list()
        accounts_response.raise_for_status()
        accounts = accounts_response.json()

        account_list = accounts if isinstance(accounts, list) else accounts.get("accounts") or accounts.get("data") or []
        if isinstance(account_list, dict):
            account_list = account_list.get("accounts") or account_list.get("items") or []
        result = []
        for account in account_list:
            account_id = account.get("account_id") or account.get("accountId")
            if not account_id:
                continue
            positions_response = trade.account_v2.get_account_position(account_id)
            positions_response.raise_for_status()
            balance = {}
            if "FUTURES" not in account.get("account_class", ""):
                balance_request = AccountBalanceRequest()
                balance_request.set_account_id(account_id)
                balance_request.set_total_asset_currency("USD")
                balance_response = trade.account_v2.client.get_response(balance_request)
                balance_response.raise_for_status()
                balance = balance_response.json()
            result.append({
                "account": account,
                "positions": positions_response.json(),
                "balance": balance,
            })

        data = {
            "accounts": result,
            "positions": normalize_positions(result, include_options=True),
            "webull_cash_usd": str(sum(
                (cash_balance_usd(item["balance"]) for item in result),
                Decimal("0"),
            )),
            "webull_source": "live",
            "sync_state": "ready",
        }
        cache_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return data
    except WebullVerificationRequired as error:
        return {**get_webull_cached_positions(), "sync_state": "awaiting_webull", "message": str(error)}
    except Exception as error:
        if isinstance(error, ServerException) and error.get_http_status() == 401:
            with trade_client_lock:
                trade_client = None
            return {**get_webull_cached_positions(), "sync_state": "awaiting_webull", "message": "Webull 授权已失效，正在重新发起验证，请留意手机 App。"}
        data = get_webull_cached_positions()
        data["sync_state"] = "failed"
        data["warning"] = f"Webull 实时同步失败，{'显示上次成功数据' if 'positions' in data else '保留当前页面数据'}：{error}"
        return data


def get_webull_cached_positions():
    if not POSITIONS_CACHE.exists():
        return {"webull_source": "unavailable"}
    cached = json.loads(POSITIONS_CACHE.read_text(encoding="utf-8"))
    return {
        **{key: cached[key] for key in ("accounts", "positions", "webull_cash_usd") if key in cached},
        "webull_source": "snapshot",
    }


def get_futu_positions():
    positions, cash, status = get_futu_portfolio()
    return {"futu_positions": positions, "futu_cash_usd": cash, **status}


def get_positions():
    with ThreadPoolExecutor(max_workers=2) as executor:
        webull = executor.submit(get_webull_positions)
        futu = executor.submit(get_futu_positions)
        return {**webull.result(), **futu.result()}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    def _is_authenticated(self):
        password = view_password()
        if not password:
            return False
        cookies = SimpleCookie()
        cookies.load(self.headers.get("Cookie", ""))
        token = cookies.get("portfolio_session")
        return bool(token and secrets.compare_digest(token.value, session_token(password)))

    def _show_login(self, error=""):
        message = f'<p class="error">{error}</p>' if error else ""
        payload = LOGIN_PAGE.replace("{error}", message).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _redirect_to_login(self):
        self.send_response(303)
        self.send_header("Location", "/login")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _send_json(self, body, status=200):
        payload = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        if urlsplit(self.path).path == "/api/portfolio/dividends":
            if not self._is_authenticated():
                return self._send_json({"error": "网页登录已失效，请刷新页面重新登录。"}, 401)
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                return self._send_json({"error": "请选择 CSV 账单文件"}, 400)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 1024 * 1024:
                    raise ValueError("账单文件请控制在 1 MB 以内")
                data = json.loads(self.rfile.read(length))
                result = import_webull_dividends(data["csv"], data["period_start"], data["as_of"], WEBULL_DIVIDENDS)
                return self._send_json(result)
            except (ValueError, KeyError, TypeError) as error:
                return self._send_json({"error": str(error)}, 400)
        if urlsplit(self.path).path != "/login":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", "0"))
        if length > 1024:
            self._show_login("密码无效")
            return
        password = parse_qs(self.rfile.read(length).decode()).get("password", [""])[0]
        expected = view_password()
        if not expected or not secrets.compare_digest(password, expected):
            self._show_login("密码错误")
            return

        cookie = f"portfolio_session={session_token(expected)}; HttpOnly; SameSite=Lax; Path=/"
        if os.environ.get("CODESPACES"):
            cookie += "; Secure"
        self.send_response(303)
        self.send_header("Set-Cookie", cookie)
        self.send_header("Location", "/index.html?webull=1")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def do_GET(self):
        query = parse_qs(urlsplit(self.path).query)
        self.path = urlsplit(self.path).path
        if self.path == "/health":
            return self._send_json({"service": "invest-portfolio", "version": 3})
        if self.path == "/login":
            return self._show_login("请先设置 PORTFOLIO_VIEW_PASSWORD" if not view_password() else "")
        if not self._is_authenticated():
            if self.path.startswith("/api/"):
                return self._send_json({"error": "网页登录已失效，请刷新页面重新登录。"}, 401)
            return self._redirect_to_login()
        if self.path == "/":
            self.path = "/index.html"
        if self.path in {"/index.html", "/index_orange_brand.html", "/portfolio-sync.js"}:
            return super().do_GET()
        routes = {
            "/api/portfolio/positions": get_positions,
            "/api/webull/positions": get_webull_positions,
            "/api/futu/positions": get_futu_positions,
            "/api/webull/analytics": get_portfolio_analytics,
            "/api/portfolio/analytics": get_portfolio_analytics,
        }
        if self.path not in routes:
            self.send_error(404)
            return

        try:
            if self.path in {"/api/portfolio/analytics", "/api/webull/analytics"}:
                periods = query.get("period", ["all"])
                if len(periods) != 1:
                    raise ValueError("请选择一个统计区间")
                body = routes[self.path](period=periods[0])
            else:
                body = routes[self.path]()
            status = 202 if body.get("sync_state") == "awaiting_webull" or body.get("futu_sync_state") == "awaiting_futu" else 200
        except ValueError as error:
            body = {"error": str(error)}
            status = 400
        except Exception as error:
            body = {"error": str(error)}
            status = 500

        self._send_json(body, status)


class Server(ThreadingHTTPServer):
    allow_reuse_address = False


if __name__ == "__main__":
    in_codespaces = bool(os.environ.get("CODESPACES"))
    server = Server(("0.0.0.0" if in_codespaces else "127.0.0.1", 8000), Handler)
    local_url = "http://127.0.0.1:8000/index.html?webull=1"
    launch_url = (access_setting("CODESPACES_PORTFOLIO_URL", "codespaces_url") or local_url) if in_codespaces else local_url
    print(f"投资地图已启动：{launch_url}")
    if not in_codespaces and "--no-browser" not in sys.argv[1:]:
        threading.Timer(0.5, webbrowser.open, args=(launch_url,)).start()
    server.serve_forever()
