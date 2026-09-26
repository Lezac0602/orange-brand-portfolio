import math

import pandas as pd

from market_data import SECTORS, WATCHLIST


def _return(close: pd.Series, days: int) -> float:
    return (close.iloc[-1] / close.iloc[-days - 1] - 1) * 100


def _rsi14(close: pd.Series) -> float:
    change = close.diff()
    gain = change.clip(lower=0).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean().iloc[-1]
    loss = (-change.clip(upper=0)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean().iloc[-1]
    if loss == 0:
        return 100.0 if gain > 0 else 50.0
    return 100 / (1 + gain / loss)


def _regime(row: dict) -> str:
    if row["close"] > row["ma50"] > row["ma200"] and row["return20_pct"] > 0 and row["rs20_pct"] > 0 and row["ma20_slope5_pct"] > 0:
        return "上升"
    if row["position52_pct"] >= 70 and row["close"] >= row["ma200"] and abs(row["return20_pct"]) <= 6:
        return "高位震荡"
    if row["position52_pct"] <= 60 and row["ma20_slope5_pct"] > 0 and row["return20_pct"] > 0 and row["rs20_pct"] > 0:
        return "筑底恢复"
    return "转弱"


def all_daily_indicators(bars: pd.DataFrame) -> pd.DataFrame:
    """Calculate the same transparent daily metrics for every configured symbol."""
    if bars.empty or "SPY" not in set(bars["symbol"]):
        raise ValueError("SIP 日线缺少 SPY，无法计算相对强弱")
    spy = bars[bars["symbol"] == "SPY"].sort_values("session").set_index("session")["close"]
    latest_session = spy.index[-1]
    rows = []
    for symbol, frame in bars.groupby("symbol"):
        frame = frame.sort_values("session").reset_index(drop=True)
        if len(frame) < 253 or frame.iloc[-1]["session"] != latest_session:
            continue
        close, high, low, volume = frame["close"], frame["high"], frame["low"], frame["volume"]
        ma20, ma50, ma200 = (close.rolling(n).mean() for n in (20, 50, 200))
        high52, low52 = high.tail(252).max(), low.tail(252).min()
        position = 50.0 if high52 == low52 else (close.iloc[-1] - low52) / (high52 - low52) * 100
        tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
        log_returns = close.pct_change().dropna().map(math.log1p)
        aligned = pd.concat([frame.set_index("session")["close"], spy], axis=1, join="inner")
        aligned.columns = ["stock", "spy"]
        if len(aligned) < 121:
            continue

        def relative(days: int) -> float:
            return _return(aligned["stock"], days) - _return(aligned["spy"], days)

        atr14 = float(tr.rolling(14).mean().iloc[-1])
        volume20, volume60 = float(volume.tail(20).mean()), float(volume.tail(60).mean())
        row = {
            "symbol": symbol, "session": latest_session, "close": float(close.iloc[-1]),
            "return1_pct": _return(close, 1), "return20_pct": _return(close, 20),
            "return60_pct": _return(close, 60), "return120_pct": _return(close, 120),
            "rs5_pct": relative(5), "rs20_pct": relative(20),
            "rs60_pct": relative(60), "rs120_pct": relative(120),
            "ma20": float(ma20.iloc[-1]), "ma50": float(ma50.iloc[-1]), "ma200": float(ma200.iloc[-1]),
            "above_ma20": bool(close.iloc[-1] > ma20.iloc[-1]),
            "above_ma50": bool(close.iloc[-1] > ma50.iloc[-1]),
            "above_ma200": bool(close.iloc[-1] > ma200.iloc[-1]),
            "ma20_slope5_pct": (ma20.iloc[-1] / ma20.iloc[-6] - 1) * 100,
            "ma50_slope5_pct": (ma50.iloc[-1] / ma50.iloc[-6] - 1) * 100,
            "position52_pct": float(position), "high52": float(high52), "low52": float(low52),
            "new_high20": bool(high.iloc[-1] >= high.iloc[-20:].max()),
            "new_low20": bool(low.iloc[-1] <= low.iloc[-20:].min()),
            "max_drawdown52_pct": float((close.tail(252) / close.tail(252).cummax() - 1).min() * 100),
            "atr14": atr14, "atr14_pct": atr14 / close.iloc[-1] * 100,
            "rv20_pct": float(log_returns.tail(20).std() * math.sqrt(252) * 100),
            "rv60_pct": float(log_returns.tail(60).std() * math.sqrt(252) * 100),
            "average_volume20": volume20,
            "average_dollar_volume20": volume20 * close.iloc[-1],
            "volume_trend": volume20 / volume60 if volume60 > 0 else 1.0,
        }
        row["regime"] = _regime(row)
        row["drawdown_from_high_pct"] = (1 - close.iloc[-1] / high52) * 100
        row["ma200_deviation_pct"] = (close.iloc[-1] / ma200.iloc[-1] - 1) * 100
        row["rsi14"] = _rsi14(close)
        row["ma20_rising"] = bool(row["ma20_slope5_pct"] > 0)
        row["depressed_score"] = round(
            min(max(row["drawdown_from_high_pct"], 0) / 50, 1) * 50
            + (1 - min(max(position / 100, 0), 1)) * 30
            + min(max(-row["ma200_deviation_pct"], 0) / 30, 1) * 20
        )
        row["recovery_score"] = (
            25 * row["ma20_rising"] + 20 * (40 <= row["rsi14"] <= 65)
            + 20 * (row["rs5_pct"] > 0) + 20 * (row["rs20_pct"] > 0)
            + 15 * (not row["new_low20"])
        )
        row["watch_score"] = min(row["depressed_score"], row["recovery_score"])
        rows.append(row)
    return pd.DataFrame(rows).sort_values("symbol").reset_index(drop=True) if rows else pd.DataFrame()


def daily_indicators(bars: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Backwards-compatible sector/watchlist view used by the Markdown report."""
    metrics = all_daily_indicators(bars)
    if metrics.empty:
        return pd.DataFrame(), pd.DataFrame()
    sectors = metrics[metrics["symbol"].isin(["SPY", "QQQ", *SECTORS])].copy()
    sectors = sectors.sort_values("rs60_pct", ascending=False).reset_index(drop=True)
    watch = metrics[metrics["symbol"].isin(WATCHLIST)].copy()
    watch = watch.sort_values("watch_score", ascending=False).reset_index(drop=True)
    return sectors, watch
