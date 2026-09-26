from datetime import datetime, time

import pandas as pd

from market_data import NY, WATCHLIST


def intraday_signals(
    bars: pd.DataFrame, trades: dict, quotes: dict, now: datetime, symbols: list[str] | None = None,
) -> pd.DataFrame:
    ny_now = now.astimezone(NY)
    market_hours = ny_now.weekday() < 5 and time(9, 35) <= ny_now.time() < time(16)
    rows = []
    for symbol in (symbols or WATCHLIST):
        frame = bars[bars["symbol"] == symbol].copy() if not bars.empty else pd.DataFrame()
        trade, quote = trades.get(symbol), quotes.get(symbol)
        row = {
            "symbol": symbol,
            "trade_price": getattr(trade, "price", None),
            "trade_time": str(getattr(trade, "timestamp", "")),
            "bid": getattr(quote, "bid_price", None) or None,
            "ask": getattr(quote, "ask_price", None) or None,
            "quote_time": str(getattr(quote, "timestamp", "")),
            "session": None, "close": None, "vwap": None, "high": None, "low": None,
            "opening_high": None, "opening_low": None, "iex_relative_volume": None,
            "signals": "", "status": "无 IEX 分钟线",
        }
        if frame.empty:
            rows.append(row)
            continue
        frame["minute"] = frame["timestamp"].dt.tz_convert(NY).dt.hour * 60 + frame["timestamp"].dt.tz_convert(NY).dt.minute
        session = frame.iloc[-1]["session"]
        today = frame[frame["session"] == session].sort_values("timestamp")
        last = today.iloc[-1]
        opening = today[today["minute"] < 575]
        volume = today["volume"].sum()
        baseline = frame[(frame["session"] < session) & (frame["minute"] <= last["minute"])]
        daily_baseline = baseline.groupby("session")["volume"].sum().tail(10)
        rvol = volume / daily_baseline.mean() if len(daily_baseline) >= 5 and daily_baseline.mean() > 0 else None
        vwap = (today["vwap"] * today["volume"]).sum() / volume if volume > 0 else None
        fresh = (now - last["timestamp"].to_pydatetime()).total_seconds() <= 300
        live = market_hours and session == str(ny_now.date()) and fresh and not opening.empty
        signals = []
        if live:
            if last["close"] > opening["high"].max() and rvol is not None and rvol >= 1.2:
                signals.append("ORB breakout candidate")
            if len(today) > 1 and vwap and last["close"] < vwap * 0.99 and last["close"] > today.iloc[-2]["close"] and rvol is not None and rvol >= 0.8:
                signals.append("VWAP mean-reversion candidate")
            if rvol is not None and rvol >= 2:
                signals.append("unusual volume candidate")
        row.update({
            "session": session, "close": float(last["close"]), "vwap": vwap,
            "high": float(today["high"].max()), "low": float(today["low"].min()),
            "opening_high": float(opening["high"].max()) if not opening.empty else None,
            "opening_low": float(opening["low"].min()) if not opening.empty else None,
            "iex_relative_volume": rvol, "signals": ", ".join(signals),
            "status": "监控中" if live else "休市或无最新 IEX 分钟线",
        })
        rows.append(row)
    return pd.DataFrame(rows)
