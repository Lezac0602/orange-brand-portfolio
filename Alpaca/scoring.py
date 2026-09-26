import pandas as pd


def _clip(value: float) -> float:
    return round(max(0.0, min(100.0, value)), 1)


def _cycle_label(score: float) -> str:
    if score >= 70:
        return "上升"
    if score >= 55:
        return "高位震荡"
    if score >= 40:
        return "筑底恢复"
    return "转弱"


def _group_row(name: str, kind: str, members: pd.DataFrame, benchmark: pd.Series | None = None) -> dict:
    member_count = len(members)
    if not member_count and benchmark is not None:
        members = benchmark.to_frame().T
    count = len(members)
    if not count:
        return {"name": name, "kind": kind, "member_count": 0, "cycle_score": 0, "cycle": "无数据"}

    def median(column: str) -> float:
        return float(members[column].median())

    p20 = float(members["above_ma20"].mean() * 100)
    p50 = float(members["above_ma50"].mean() * 100)
    p200 = float(members["above_ma200"].mean() * 100)
    advances = float((members["return1_pct"] > 0).mean() * 100)
    highs, lows = int(members["new_high20"].sum()), int(members["new_low20"].sum())
    return20 = float(benchmark["return20_pct"]) if benchmark is not None else median("return20_pct")
    return60 = float(benchmark["return60_pct"]) if benchmark is not None else median("return60_pct")
    return120 = float(benchmark["return120_pct"]) if benchmark is not None else median("return120_pct")
    rs20 = float(benchmark["rs20_pct"]) if benchmark is not None else median("rs20_pct")
    rs60 = float(benchmark["rs60_pct"]) if benchmark is not None else median("rs60_pct")
    volume_trend = median("volume_trend")
    trend_score = _clip((p20 + p50 + p200) / 3)
    rs_score = _clip(50 + rs20 * 2 + rs60)
    breadth_score = _clip(.45 * p20 + .25 * p50 + .15 * advances + .15 * (50 + 50 * (highs - lows) / count))
    direction = 1 if return20 >= 0 else -1
    volume_score = _clip(50 + (volume_trend - 1) * 100 * direction)
    risk_score = _clip(100 - median("rv20_pct") * 1.5 - median("atr14_pct") * 5)
    cycle_score = _clip(.30 * trend_score + .25 * rs_score + .25 * breadth_score + .10 * volume_score + .10 * risk_score)
    return {
        "name": name, "kind": kind, "member_count": member_count,
        "return20_pct": return20, "return60_pct": return60, "return120_pct": return120,
        "rs20_pct": rs20, "rs60_pct": rs60,
        "pct_above_ma20": p20, "pct_above_ma50": p50, "pct_above_ma200": p200,
        "new_high20_count": highs, "new_low20_count": lows, "advancers_pct": advances,
        "median_return20_pct": median("return20_pct"), "median_return60_pct": median("return60_pct"),
        "position52_pct": median("position52_pct"), "atr14_pct": median("atr14_pct"),
        "rv20_pct": median("rv20_pct"), "volume_trend": volume_trend,
        "trend_score": trend_score, "relative_strength_score": rs_score,
        "breadth_score": breadth_score, "volume_score": volume_score,
        "risk_score": risk_score, "cycle_score": cycle_score, "cycle": _cycle_label(cycle_score),
    }


def score_groups(metrics: pd.DataFrame, config: dict) -> pd.DataFrame:
    if metrics.empty:
        return pd.DataFrame()
    indexed = metrics.set_index("symbol", drop=False)
    rows = []
    for etf, definition in config["sector_etfs"].items():
        symbols = [symbol for symbol, stock in config["stocks"].items() if stock["primary_sector"] == definition["name"]]
        members = indexed.loc[indexed.index.intersection(symbols)]
        benchmark = indexed.loc[etf] if etf in indexed.index else None
        row = _group_row(definition["name_zh"], "Sector", members, benchmark)
        row["symbol"] = etf
        rows.append(row)
    for theme, definition in config["themes"].items():
        members = indexed.loc[indexed.index.intersection(definition["symbols"])]
        row = _group_row(theme, "Theme", members)
        row["symbol"] = ""
        rows.append(row)
    return pd.DataFrame(rows).sort_values(["kind", "cycle_score"], ascending=[True, False]).reset_index(drop=True)
