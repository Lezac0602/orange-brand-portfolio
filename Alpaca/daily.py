import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from alpaca.common.exceptions import APIError
from alpaca.data.historical import StockHistoricalDataClient
from requests.exceptions import RequestException

from config import credentials
from indicators import all_daily_indicators
from main import describe_error
from market_data import DAILY_SYMBOLS, NY, SECTORS, daily_sip_bars, iex_latest, iex_minute_bars
from scanner import scan_candidates
from scoring import score_groups
from strategies import intraday_signals
from universe import load_universe


ROOT = Path(__file__).parent


def _number(value, digits=1):
    return "—" if pd.isna(value) else f"{value:.{digits}f}"


def _table(frame: pd.DataFrame, columns: list[tuple[str, str, int | None]]) -> str:
    header = "| " + " | ".join(title for _, title, _ in columns) + " |"
    rule = "| " + " | ".join("---" for _ in columns) + " |"
    lines = [header, rule]
    for _, row in frame.iterrows():
        cells = []
        for key, _, digits in columns:
            value = row[key]
            cells.append(_number(value, digits) if digits is not None else str(value or "—"))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def report(now: datetime, sectors: pd.DataFrame, watch: pd.DataFrame, intraday: pd.DataFrame, missing: list[str], iex_error: str = "") -> str:
    asof = sectors.iloc[0]["session"] if not sectors.empty else "无可用日线"
    parts = [f"# 市场日报 {now.astimezone(NY).date()}", f"SIP 日线截至 {asof}；日内数据源 IEX。所有 IEX 成交量、VWAP、价格与信号仅代表 IEX。"]
    if missing:
        parts.append("历史数据不足或未更新：" + ", ".join(missing))
    parts += ["## MARKET REGIME", _table(sectors[sectors["symbol"].isin(["SPY", "QQQ"])], [
        ("symbol", "代码", None), ("regime", "周期", None), ("return20_pct", "20日%", 1),
        ("rs60_pct", "相对SPY 60日%", 1), ("position52_pct", "52周位置%", 1),
    ]) if not sectors.empty else "无有效数据"]
    parts += ["## SECTOR", _table(sectors[~sectors["symbol"].isin(["SPY", "QQQ"])], [
        ("symbol", "代码", None), ("regime", "周期", None), ("return20_pct", "20日%", 1),
        ("return60_pct", "60日%", 1), ("rs60_pct", "相对SPY 60日%", 1),
        ("ma20_slope5_pct", "MA20斜率%", 1),
    ]) if not sectors.empty else "无有效数据"]
    parts += ["## LOW POINT WATCH", _table(watch, [
        ("symbol", "代码", None), ("depressed_score", "Depressed", 0),
        ("recovery_score", "Recovery", 0), ("watch_score", "综合", 0),
        ("drawdown_from_high_pct", "距高点回撤%", 1), ("rsi14", "RSI14", 1),
        ("rs20_pct", "相对SPY 20日%", 1),
    ]) if not watch.empty else "无有效数据"]
    parts += ["## INTRADAY"]
    if iex_error:
        parts.append("IEX 请求失败：" + iex_error)
    parts.append(_table(intraday, [
        ("symbol", "代码", None), ("session", "分钟线日期", None), ("trade_price", "最新成交", 2),
        ("bid", "IEX买价", 2), ("ask", "IEX卖价", 2),
        ("vwap", "IEX VWAP", 2), ("high", "IEX高", 2), ("low", "IEX低", 2),
        ("opening_high", "OR高", 2), ("opening_low", "OR低", 2),
        ("iex_relative_volume", "IEX RVOL", 2), ("signals", "候选信号", None), ("status", "状态", None),
    ]))
    parts.append("候选信号只作监控；休市或当日分钟线超过 5 分钟未更新时不会生成信号。最新成交/报价可能是上一交易日的最后事件，不能视为当前可成交价格。")
    return "\n\n".join(parts) + "\n"


def main() -> int:
    try:
        key, secret = credentials()
    except ValueError as error:
        print(error)
        return 2
    client = StockHistoricalDataClient(key, secret)
    now = datetime.now(timezone.utc)
    try:
        daily = daily_sip_bars(client, now)
        if daily.empty:
            raise ValueError("SIP 返回空数据；检查历史行情权限和交易日期")
        config = load_universe()
        metrics = all_daily_indicators(daily)
        sectors = metrics[metrics["symbol"].isin(["SPY", "QQQ", *SECTORS])].sort_values("rs60_pct", ascending=False)
        watch = metrics[metrics["symbol"].isin(config["stocks"])].sort_values("watch_score", ascending=False).head(20)
        groups = score_groups(metrics, config)
        scanner = scan_candidates(metrics, config)
    except (APIError, RequestException, ValueError, KeyError) as error:
        print("SIP 历史分析失败：" + describe_error(error))
        return 1
    present = set(metrics.get("symbol", []))
    missing = [symbol for symbol in DAILY_SYMBOLS if symbol not in present]

    intraday_symbols = scanner[scanner["category"] != "Weakening"]["symbol"].drop_duplicates().head(config["settings"]["max_intraday_symbols"]).tolist() if not scanner.empty else []
    if not intraday_symbols:
        intraday_symbols = watch["symbol"].head(config["settings"]["max_intraday_symbols"]).tolist()

    iex_error = ""
    minutes = pd.DataFrame(columns=["symbol", "timestamp", "open", "high", "low", "close", "volume", "trade_count", "vwap", "session"])
    trades, quotes = {}, {}
    try:
        minutes = iex_minute_bars(client, now, intraday_symbols)
    except (APIError, RequestException, ValueError) as error:
        iex_error = "分钟线：" + describe_error(error)
    try:
        trades, quotes = iex_latest(client, intraday_symbols)
    except (APIError, RequestException, ValueError) as error:
        iex_error += "；最新成交/报价：" + describe_error(error)
    intraday = intraday_signals(minutes, trades, quotes, now, intraday_symbols)

    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "reports").mkdir(exist_ok=True)
    with sqlite3.connect(ROOT / "data" / "market.sqlite3") as db:
        for name, frame in (("raw_sip_daily", daily), ("raw_iex_minute", minutes),
                            ("sector_indicators", sectors), ("stock_indicators", metrics),
                            ("group_scores", groups), ("scanner_results", scanner),
                            ("intraday_results", intraday)):
            if frame.columns.empty:
                db.execute(f"DROP TABLE IF EXISTS {name}")
            else:
                frame.to_sql(name, db, if_exists="replace", index=False)
    output = ROOT / "reports" / f"daily-{now.astimezone(NY).date()}.md"
    content = report(now, sectors, watch, intraday, missing, iex_error)
    output.write_text(content, encoding="utf-8")
    print(content)
    print(f"已保存：{output}")
    print("动态网站：运行 python Alpaca/web.py 后打开 http://127.0.0.1:8000")
    return 0 if not iex_error and not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
