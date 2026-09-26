from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from alpaca.common.exceptions import APIError
from alpaca.data.historical import StockHistoricalDataClient
from requests.exceptions import RequestException

from config import credentials
from market_data import FEED, SYMBOL, latest_bar, latest_quote, latest_trade, recent_day_bars


def describe_error(error: Exception) -> str:
    if isinstance(error, APIError):
        status = getattr(error, "status_code", None)
        if status == 401:
            return "401 认证失败；检查 .env 中的 ALPACA_API_KEY / ALPACA_API_SECRET"
        if status == 403 or "subscription" in str(error).lower() or "feed" in str(error).lower():
            return f"行情权限或 feed 不可用；已指定免费 IEX，请检查 Alpaca 订阅（HTTP {status}）"
        return f"Alpaca API 错误：{error}"
    if isinstance(error, RequestException):
        return f"网络请求失败；检查网络和 data.alpaca.markets 连通性：{error}"
    return str(error)


def show_age(label: str, timestamp: datetime | None, now: datetime) -> None:
    if timestamp is None:
        print(f"{label} 数据时间：未知")
        return
    print(f"{label} 数据时间：{timestamp.isoformat()}")
    ny = now.astimezone(ZoneInfo("America/New_York"))
    regular_hours = ny.weekday() < 5 and time(9, 30) <= ny.time() < time(16)
    if regular_hours and timestamp.astimezone(ny.tzinfo).date() == ny.date():
        print(f"{label} 距请求时刻：{max(0, (now - timestamp).total_seconds()):.0f} 秒（IEX 最后一次事件，不能单凭此值判断传输延迟）")
    else:
        print(f"{label} 距请求时刻：非当日常规交易时段数据，不能据此判断传输延迟")


def main() -> int:
    try:
        key, secret = credentials()
    except ValueError as error:
        print(error)
        return 2

    client = StockHistoricalDataClient(key, secret)
    now = datetime.now(timezone.utc)
    print(f"股票：{SYMBOL}；数据源：{FEED.value}；请求时间：{now.isoformat()}")
    failures = 0

    try:
        bars = recent_day_bars(client, now)
        if bars.empty:
            print("最近 14 天没有 RKLB 的 IEX 分钟线；可能是该交易所无成交或 symbol 无数据")
            failures += 1
        else:
            print(f"最近有数据的交易日：{bars.iloc[-1]['timestamp'].tz_convert('America/New_York').date()}；1-minute bars：{len(bars)} 根")
            print(bars)
            show_age("最后一根分钟线", bars.iloc[-1]["timestamp"].to_pydatetime(), now)
    except (APIError, RequestException, ValueError, KeyError) as error:
        print(f"1-minute bars 失败：{describe_error(error)}")
        failures += 1

    for label, fetch, fields in (
        ("latest trade", latest_trade, ("price", "size")),
        ("latest quote", latest_quote, ("bid_price", "ask_price", "bid_size", "ask_size")),
        ("latest 1-minute bar", latest_bar, ("open", "high", "low", "close", "volume", "trade_count", "vwap")),
    ):
        try:
            item = fetch(client)
            if item is None:
                print(f"{label}：IEX 暂无 {SYMBOL} 数据")
                failures += 1
                continue
            print(f"{label} 成功：" + ", ".join(f"{field}={getattr(item, field, None)}" for field in fields))
            show_age(label, item.timestamp, now)
        except (APIError, RequestException, ValueError) as error:
            print(f"{label} 失败：{describe_error(error)}")
            failures += 1

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
