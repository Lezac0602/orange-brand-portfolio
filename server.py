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
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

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


def normalize_positions(accounts):
    positions = []
    for item in accounts:
        for position in item["positions"]:
            if position.get("instrument_type", "EQUITY") != "EQUITY":
                continue
            quantity = Decimal(position.get("quantity", "0"))
            last_price = Decimal(position.get("last_price", "0"))
            positions.append({
                "symbol": position.get("symbol", "").upper(),
                "quantity": str(quantity),
                "cost_price": position.get("cost_price", "0"),
                "last_price": str(last_price),
                "market_value": str(quantity * last_price),
                "currency": position.get("currency", ""),
                "instrument_type": position.get("instrument_type", ""),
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


def normalize_futu_symbol(code):
    code = str(code or "").upper()
    return code.split(".", 1)[1] if "." in code else code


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


def get_futu_portfolio_live():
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

            for _, row in positions.iterrows():
                quantity = number(row.get("qty"))
                if quantity <= 0:
                    continue
                symbol = normalize_futu_symbol(row.get("code"))
                cost_price = number(row.get("cost_price"))
                last_price = number(row.get("nominal_price"))
                market_value = number(row.get("market_val"))
                item = merged.setdefault(symbol, {
                    "symbol": symbol,
                    "quantity": Decimal("0"),
                    "cost_value": Decimal("0"),
                    "market_value": Decimal("0"),
                    "unrealized_profit_loss": Decimal("0"),
                    "currency": str(row.get("currency") or currency_name),
                })
                item["quantity"] += quantity
                item["cost_value"] += quantity * cost_price
                item["market_value"] += market_value if market_value else quantity * last_price
                item["unrealized_profit_loss"] += number(row.get("pl_val"))

            ret, account_info = context.accinfo_query(
                trd_env=trd_env,
                acc_id=acc_id,
                refresh_cache=True,
                currency=currency,
            )
            if ret != RET_OK:
                raise RuntimeError(f"Futu asset query failed: {account_info}")
            if not account_info.empty:
                cash_usd += number(account_info.iloc[0].get("cash"))

        normalized = []
        for item in merged.values():
            quantity = item["quantity"]
            market_value = item["market_value"]
            normalized.append({
                "symbol": item["symbol"],
                "quantity": str(quantity),
                "cost_price": str(item["cost_value"] / quantity if quantity else Decimal("0")),
                "last_price": str(market_value / quantity if quantity else Decimal("0")),
                "market_value": str(market_value),
                "currency": item["currency"],
                "unrealized_profit_loss": str(item["unrealized_profit_loss"]),
            })
        normalized.sort(key=lambda item: item["symbol"])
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


def number(value):
    try:
        result = Decimal(str(value or "0"))
        return result if result.is_finite() else Decimal("0")
    except Exception:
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


def order_time(order):
    value = order.get("filled_time_at") or order.get("place_time_at")
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def get_order_groups(trade, account_id, start_date, end_date):
    request_count = 0

    def fetch_range(start, end):
        nonlocal request_count
        if request_count:
            time.sleep(1.05)
        response = trade.order_v3.get_order_history(
            account_id,
            page_size=100,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
        )
        request_count += 1
        response.raise_for_status()
        payload = response.json()
        groups = payload if isinstance(payload, list) else next(
            (value for value in payload.values() if isinstance(value, list)), []
        ) if isinstance(payload, dict) else []

        # The HK endpoint currently ignores end_date, so keep only the requested range.
        inside = []
        for group in groups:
            times = [order_time(order) for order in group.get("orders", [])]
            group_date = next((value.date() for value in times if value), None)
            if group_date and start <= group_date <= end:
                inside.append(group)

        if len(inside) < 100:
            return inside
        if start == end:
            raise RuntimeError(f"{start} 当天成交超过 100 组，当前 SDK 无法完整分页")
        middle = start + (end - start) // 2
        return fetch_range(start, middle) + fetch_range(middle + timedelta(days=1), end)

    return fetch_range(start_date, end_date)


def calculate_portfolio_analytics(opening_positions, current_positions, fills, total_cash=Decimal("0")):
    opening = {
        item["symbol"].upper(): {
            "quantity": number(item.get("quantity")),
            "average": number(item.get("cost_price")),
        }
        for item in opening_positions
        if item.get("symbol")
    }
    book = {
        symbol: {
            "quantity": item["quantity"],
            "cost": item["quantity"] * item["average"],
        }
        for symbol, item in opening.items()
    }
    stats = defaultdict(lambda: {
        "buy_quantity": Decimal("0"),
        "buy_cost": Decimal("0"),
        "sell_quantity": Decimal("0"),
        "realized": Decimal("0"),
        "unmatched_sell": Decimal("0"),
    })

    for order in sorted(fills, key=lambda item: order_time(item) or datetime.min.replace(tzinfo=timezone.utc)):
        symbol = str(order.get("symbol", "")).upper()
        side = str(order.get("side", "")).upper()
        quantity = number(order.get("filled_quantity"))
        price = number(order.get("filled_price"))
        if not symbol or quantity <= 0:
            continue

        position = book.setdefault(symbol, {"quantity": Decimal("0"), "cost": Decimal("0")})
        item = stats[symbol]
        if side == "BUY":
            position["quantity"] += quantity
            position["cost"] += quantity * price
            item["buy_quantity"] += quantity
            item["buy_cost"] += quantity * price
        elif side == "SELL":
            item["sell_quantity"] += quantity
            matched = min(quantity, max(position["quantity"], Decimal("0")))
            if matched:
                average = position["cost"] / position["quantity"]
                item["realized"] += matched * (price - average)
                position["cost"] -= matched * average
                position["quantity"] -= matched
            item["unmatched_sell"] += quantity - matched

    current = {
        item["symbol"].upper(): item
        for item in current_positions
        if item.get("symbol")
    }
    total_market_value = sum(
        (number(item.get("quantity")) * number(item.get("last_price")) for item in current.values()),
        Decimal("0"),
    )
    total_funds = total_market_value + number(total_cash)
    rows = []
    for symbol in set(opening) | set(stats) | set(current):
        live = current.get(symbol, {})
        quantity = number(live.get("quantity"))
        position_cost = number(live.get("cost_price"))
        last_price = number(live.get("last_price"))
        unrealized = number(live.get("unrealized_profit_loss"))
        item = stats[symbol]
        initial = opening.get(symbol, {"quantity": Decimal("0"), "average": Decimal("0")})
        historical_quantity = initial["quantity"] + item["buy_quantity"]
        historical_value = initial["quantity"] * initial["average"] + item["buy_cost"]
        historical_cost = historical_value / historical_quantity if historical_quantity else Decimal("0")
        market_value = quantity * last_price
        position_value = quantity * position_cost
        total_pnl = unrealized + item["realized"]
        calculated = book.get(symbol, {"quantity": Decimal("0"), "cost": Decimal("0")})
        calculated_cost = (
            calculated["cost"] / calculated["quantity"] if calculated["quantity"] else Decimal("0")
        )
        reconciled = (
            abs(calculated["quantity"] - quantity) <= Decimal("0.00001")
            and (not quantity or abs(calculated_cost - position_cost) <= Decimal("0.03"))
            and not item["unmatched_sell"]
        )
        rows.append({
            "symbol": symbol,
            "weight_pct": str(market_value / total_market_value * 100 if total_market_value else 0),
            "fund_weight_pct": str(market_value / total_funds * 100 if total_funds else 0),
            "market_value": str(market_value),
            "quantity": str(quantity),
            "position_cost": str(position_cost) if quantity else None,
            "historical_cost": str(historical_cost) if historical_quantity else None,
            "last_price": str(last_price) if quantity else None,
            "unrealized_pnl": str(unrealized),
            "unrealized_pnl_pct": str(unrealized / position_value * 100) if position_value else None,
            "realized_pnl": str(item["realized"]),
            "total_pnl": str(total_pnl),
            "total_pnl_pct": str(total_pnl / historical_value * 100) if historical_value else None,
            "invested_value": str(historical_value),
            "reconciled": reconciled,
        })

    rows.sort(key=lambda item: (-number(item["weight_pct"]), item["symbol"]))
    total_unrealized = sum((number(item["unrealized_pnl"]) for item in rows), Decimal("0"))
    total_realized = sum((number(item["realized_pnl"]) for item in rows), Decimal("0"))
    total_pnl = total_unrealized + total_realized
    total_invested = sum((number(item["invested_value"]) for item in rows), Decimal("0"))
    return {
        "total_market_value": str(total_market_value),
        "total_funds": str(total_funds),
        "invested_fund_weight_pct": str(total_market_value / total_funds * 100 if total_funds else 0),
        "total_unrealized_pnl": str(total_unrealized),
        "total_realized_pnl": str(total_realized),
        "total_pnl": str(total_pnl),
        "return_methods": {
            "simple": {
                "rate_pct": str(total_pnl / total_invested * 100) if total_invested else None,
                "pnl": str(total_pnl),
            },
            "money_weighted": {
                "rate_pct": None,
                "reason": "Webull API 未提供入金/出金时间序列",
            },
            "time_weighted": {
                "rate_pct": None,
                "reason": "Webull API 未提供现金流节点的历史账户净值",
            },
        },
        "rows": rows,
    }


def get_portfolio_analytics():
    baseline = ensure_cost_baseline()
    live = get_webull_positions()
    if live.get("sync_state") == "awaiting_webull":
        return live
    if live.get("warning"):
        raise RuntimeError(live["warning"])
    account = next(
        (item for item in live["accounts"] if "FUTURES" not in item["account"].get("account_class", "")),
        None,
    )
    if not account:
        raise RuntimeError("没有找到 Webull 股票账户")

    snapshot_at = datetime.fromisoformat(baseline["snapshot_at"]).astimezone(timezone.utc)
    groups = get_order_groups(
        get_trade_client(),
        account["account"].get("account_id") or account["account"].get("accountId"),
        snapshot_at.date(),
        datetime.now(timezone.utc).date(),
    )
    seen = set()
    fills = []
    for group in groups:
        for order in group.get("orders", []):
            key = order.get("order_id") or order.get("client_order_id")
            filled_at = order_time(order)
            if key in seen or not filled_at or filled_at < snapshot_at:
                continue
            seen.add(key)
            if number(order.get("filled_quantity")) > 0:
                fills.append(order)

    result = calculate_portfolio_analytics(
        baseline.get("positions", []), live.get("positions", []), fills,
        live.get("webull_cash_usd", "0"),
    )
    result.update({
        "as_of": datetime.now(timezone.utc).isoformat(),
        "period_start": snapshot_at.isoformat(),
        "filled_orders": len(fills),
        "fees_included": False,
    })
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
            "positions": normalize_positions(result),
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
        }
        if self.path not in routes:
            self.send_error(404)
            return

        try:
            body = routes[self.path]()
            status = 202 if body.get("sync_state") == "awaiting_webull" or body.get("futu_sync_state") == "awaiting_futu" else 200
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
