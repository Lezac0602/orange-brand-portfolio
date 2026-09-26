import pandas as pd


def _clip(value: float) -> int:
    return round(max(0.0, min(100.0, value)))


def scan_candidates(metrics: pd.DataFrame, config: dict, limit_per_category: int = 12) -> pd.DataFrame:
    if metrics.empty:
        return pd.DataFrame()
    settings = config["settings"]
    stocks = metrics[metrics["symbol"].isin(config["stocks"])].copy()
    stocks = stocks[
        (stocks["close"] >= settings["min_price"])
        & (stocks["average_dollar_volume20"] >= settings["min_average_dollar_volume_20d"])
    ]
    rows = []
    for _, metric in stocks.iterrows():
        definition = config["stocks"][metric["symbol"]]
        categories = []
        if metric["return20_pct"] > 5 and metric["rs20_pct"] > 0 and metric["above_ma20"] and metric["above_ma50"]:
            categories.append(("Momentum", _clip(50 + metric["return20_pct"] * 1.5 + metric["rs20_pct"] * 2)))
        if metric["watch_score"] >= 35 and metric["ma20_rising"]:
            categories.append(("Low / Recovery", int(metric["watch_score"])))
        if metric["position52_pct"] >= 85 and metric["return20_pct"] > 0 and metric["volume_trend"] >= 1:
            categories.append(("Breakout", _clip(metric["position52_pct"] * .7 + min(metric["volume_trend"], 2) * 15)))
        if not metric["above_ma20"] and metric["return20_pct"] < 0 and metric["rs20_pct"] < 0:
            categories.append(("Weakening", _clip(50 + abs(metric["return20_pct"]) * 2 + abs(metric["rs20_pct"]))))
        for category, score in categories:
            rows.append({
                "category": category, "symbol": metric["symbol"], "score": score,
                "primary_sector": definition["primary_sector"],
                "sub_industry": definition["sub_industry"],
                "theme_tags": definition["theme_tags"],
                "return20_pct": float(metric["return20_pct"]), "rs20_pct": float(metric["rs20_pct"]),
                "position52_pct": float(metric["position52_pct"]),
                "volume_trend": float(metric["volume_trend"]),
                "average_dollar_volume20": float(metric["average_dollar_volume20"]),
            })
    if not rows:
        return pd.DataFrame()
    result = pd.DataFrame(rows).sort_values(["category", "score"], ascending=[True, False])
    return result.groupby("category", sort=False).head(limit_per_category).reset_index(drop=True)
