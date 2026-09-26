from html import escape
from pathlib import Path

import pandas as pd

from market_data import NY


ROOT = Path(__file__).parent
SECTOR_NAMES = {
    "XLK": "科技", "XLF": "金融", "XLE": "能源", "XLI": "工业", "XLV": "医疗",
    "XLY": "可选消费", "XLP": "必需消费", "XLU": "公用事业", "XLB": "原材料",
    "XLRE": "房地产", "XLC": "通信",
}
REGIME_CLASS = {"上升": "up", "高位震荡": "high", "筑底恢复": "recover", "转弱": "down"}
SIGNAL_NAMES = {
    "ORB breakout candidate": "OR 突破", "VWAP mean-reversion candidate": "VWAP 回归",
    "unusual volume candidate": "放量",
}


def _safe(value):
    return escape(str(value), quote=True)


def _number(value, decimals=1, signed=False):
    if value is None or pd.isna(value):
        return "—"
    return f"{value:+.{decimals}f}" if signed else f"{value:.{decimals}f}"


def _tone(value):
    return "positive" if value >= 0 else "negative"


def _sparkline(daily, symbol):
    closes = daily[daily["symbol"] == symbol]["close"].tail(60).tolist()
    if len(closes) < 2:
        return "—"
    low, span = min(closes), max(closes) - min(closes)
    points = " ".join(f"{i * 100 / (len(closes) - 1):.1f},{27 - (value - low) / (span or 1) * 24:.1f}" for i, value in enumerate(closes))
    color = "#78f0c3" if closes[-1] >= closes[0] else "#ff8686"
    return f'<svg class="sparkline" viewBox="0 0 100 30" role="img" aria-label="{symbol} 近60日走势"><polyline fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" points="{points}"/></svg>'


def render_dashboard(now, daily, sectors, watch, intraday, iex_error=""):
    report_date = str(now.astimezone(NY).date())
    sip_date = str(sectors.iloc[0]["session"]) if not sectors.empty else "暂无"
    iex_date = str(intraday["session"].dropna().max()) if not intraday.empty and intraday["session"].notna().any() else "暂无"
    market = {row["symbol"]: row for _, row in sectors.iterrows()}
    sector_only = sectors[~sectors["symbol"].isin(["SPY", "QQQ"])] if not sectors.empty else sectors
    top_sector = sector_only.iloc[0] if not sector_only.empty else None
    top_watch = watch.iloc[0] if not watch.empty else None

    stats = []
    for label, value, sub in (
        ("SPY · 市场", market["SPY"]["regime"] if "SPY" in market else "—", f"20日 {_number(market['SPY']['return20_pct'], signed=True)}%" if "SPY" in market else "暂无数据"),
        ("QQQ · 成长", market["QQQ"]["regime"] if "QQQ" in market else "—", f"20日 {_number(market['QQQ']['return20_pct'], signed=True)}%" if "QQQ" in market else "暂无数据"),
        ("最强板块", top_sector["symbol"] if top_sector is not None else "—", f"相对SPY 60日 {_number(top_sector['rs60_pct'], signed=True)}%" if top_sector is not None else "暂无数据"),
        ("低位恢复", top_watch["symbol"] if top_watch is not None else "—", f"低位 {_number(top_watch['depressed_score'], 0)} / 恢复 {_number(top_watch['recovery_score'], 0)}" if top_watch is not None else "暂无数据"),
    ):
        stats.append(f'<div class="stat"><span class="stat-label">{_safe(label)}</span><strong class="stat-value">{_safe(value)}</strong><span class="stat-sub">{_safe(sub)}</span></div>')

    sector_rows = []
    for _, row in sector_only.iterrows():
        symbol = row["symbol"]
        regime = row["regime"]
        sector_rows.append(
            f'<tr><td class="symbol">{_safe(symbol)}<small>{_safe(SECTOR_NAMES.get(symbol, ""))}</small></td>'
            f'<td>{_sparkline(daily, symbol)}</td>'
            f'<td><span class="regime {REGIME_CLASS.get(regime, "down")}">{_safe(regime)}</span></td>'
            f'<td class="{_tone(row["return20_pct"])}">{_number(row["return20_pct"], signed=True)}%</td>'
            f'<td class="{_tone(row["return60_pct"])}">{_number(row["return60_pct"], signed=True)}%</td>'
            f'<td class="{_tone(row["rs60_pct"])}">{_number(row["rs60_pct"], signed=True)}%</td>'
            f'<td>{_number(row["position52_pct"], 0)}%</td></tr>'
        )

    watch_cards = []
    for _, row in watch.iterrows():
        depressed, recovery = int(row["depressed_score"]), int(row["recovery_score"])
        watch_cards.append(
            f'<article class="watch-card"><div class="watch-head"><strong>{_safe(row["symbol"])}</strong><span>{int(row["watch_score"])}</span></div>'
            f'<div class="watch-sub">RSI {_number(row["rsi14"], 0)} · MA20 {"↑" if row["ma20_rising"] else "↓"}</div>'
            f'<div class="bar-label"><span>低位</span><b>{depressed}</b></div><div class="track"><div class="fill pink" style="width:{depressed}%"></div></div>'
            f'<div class="bar-label"><span>恢复</span><b>{recovery}</b></div><div class="track"><div class="fill cyan" style="width:{recovery}%"></div></div>'
            f'<div class="watch-foot"><span>高点回撤 {_number(row["drawdown_from_high_pct"], 1)}%</span><span>RS20 {_number(row["rs20_pct"], 1, True)}%</span></div></article>'
        )

    intraday_rows = []
    for _, row in intraday.iterrows():
        signals = [_safe(SIGNAL_NAMES.get(item.strip(), item.strip())) for item in row["signals"].split(",") if item.strip()]
        signal_html = f'<span class="signal">{" / ".join(signals)}</span>' if signals else '<span class="quiet">—</span>'
        price = _number(row["trade_price"], 2)
        rvol = _number(row["iex_relative_volume"], 2)
        status = "实时" if row["status"] == "监控中" else "待更新"
        intraday_rows.append(
            f'<tr><td class="symbol">{_safe(row["symbol"])}<small>{_safe(row["session"] or "暂无分钟线")} · {status}</small></td>'
            f'<td>{price if price == "—" else "$" + price}</td>'
            f'<td>{_number(row["bid"], 2)} / {_number(row["ask"], 2)}</td>'
            f'<td>{_number(row["vwap"], 2)}</td>'
            f'<td>{_number(row["high"], 2)} / {_number(row["low"], 2)}</td>'
            f'<td>{_number(row["opening_high"], 2)} / {_number(row["opening_low"], 2)}</td>'
            f'<td>{rvol + "x" if rvol != "—" else rvol}</td>'
            f'<td>{signal_html}</td></tr>'
        )

    template = (ROOT / "dashboard_template.html").read_text(encoding="utf-8")
    for marker, value in {
        "REPORT_DATE": report_date, "SIP_DATE": sip_date, "IEX_DATE": iex_date,
        "STATS": "".join(stats), "SECTOR_ROWS": "".join(sector_rows),
        "WATCH_CARDS": "".join(watch_cards), "INTRADAY_ROWS": "".join(intraday_rows),
        "INTRADAY_BADGE": "IEX 数据不可用" if iex_error else "监控中" if "监控中" in set(intraday.get("status", [])) else "非交易时段",
    }.items():
        template = template.replace("{{" + marker + "}}", value)
    output = ROOT / "dashboard.html"
    output.write_text(template, encoding="utf-8")
    return output
