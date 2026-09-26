from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd
from alpaca.data.enums import DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import (
    StockBarsRequest,
    StockLatestBarRequest,
    StockLatestQuoteRequest,
    StockLatestTradeRequest,
)
from alpaca.data.timeframe import TimeFrame

from universe import all_daily_symbols, load_universe


SYMBOL = "RKLB"
FEED = DataFeed.IEX
COLUMNS = ["timestamp", "open", "high", "low", "close", "volume", "trade_count", "vwap"]
UNIVERSE = load_universe()
SECTORS = list(UNIVERSE["sector_etfs"])
# Kept for the single-symbol diagnostics and backwards-compatible tests. The
# monitor itself selects its intraday list dynamically from the scanner.
WATCHLIST = ["RKLB", "HIMS", "NVDA", "MSFT", "COIN"]
DAILY_SYMBOLS = all_daily_symbols(UNIVERSE)
NY = ZoneInfo("America/New_York")


def recent_day_bars(client: StockHistoricalDataClient, now: datetime | None = None) -> pd.DataFrame:
    now = now or datetime.now(timezone.utc)
    bars = client.get_stock_bars(StockBarsRequest(
        symbol_or_symbols=SYMBOL,
        timeframe=TimeFrame.Minute,
        start=now - timedelta(days=14),
        end=now,
        feed=FEED,
    )).df
    if bars.empty:
        return pd.DataFrame(columns=COLUMNS)
    bars = bars.xs(SYMBOL, level="symbol").reset_index()
    bars["timestamp"] = pd.to_datetime(bars["timestamp"], utc=True)
    trading_date = bars["timestamp"].dt.tz_convert("America/New_York").dt.date.max()
    bars = bars[bars["timestamp"].dt.tz_convert("America/New_York").dt.date == trading_date]
    return bars[COLUMNS].sort_values("timestamp").reset_index(drop=True)


def latest_trade(client: StockHistoricalDataClient):
    return client.get_stock_latest_trade(StockLatestTradeRequest(symbol_or_symbols=SYMBOL, feed=FEED)).get(SYMBOL)


def latest_quote(client: StockHistoricalDataClient):
    return client.get_stock_latest_quote(StockLatestQuoteRequest(symbol_or_symbols=SYMBOL, feed=FEED)).get(SYMBOL)


def latest_bar(client: StockHistoricalDataClient):
    return client.get_stock_latest_bar(StockLatestBarRequest(symbol_or_symbols=SYMBOL, feed=FEED)).get(SYMBOL)


def _frame(bars) -> pd.DataFrame:
    frame = bars.df
    if frame.empty:
        return pd.DataFrame(columns=["symbol", *COLUMNS, "session"])
    frame = frame.reset_index()
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True)
    frame["session"] = frame["timestamp"].dt.tz_convert(NY).dt.date.astype(str)
    return frame[["symbol", *COLUMNS, "session"]].sort_values(["symbol", "timestamp"]).reset_index(drop=True)


def daily_sip_bars(client: StockHistoricalDataClient, now: datetime, symbols: list[str] | None = None) -> pd.DataFrame:
    # A daily bar is only included after the US close; the free SIP window ends 20 minutes ago.
    end = now - timedelta(minutes=20)
    if end.astimezone(NY).time() < time(16):
        end = datetime.combine(end.astimezone(NY).date(), time.min, NY)
    return _frame(client.get_stock_bars(StockBarsRequest(
        symbol_or_symbols=symbols or DAILY_SYMBOLS,
        timeframe=TimeFrame.Day,
        start=end - timedelta(days=420),
        end=end,
        feed=DataFeed.SIP,
    )))


def iex_minute_bars(
    client: StockHistoricalDataClient, now: datetime, symbols: list[str] | None = None, lookback_days: int = 21,
) -> pd.DataFrame:
    symbols = symbols or WATCHLIST
    frame = _frame(client.get_stock_bars(StockBarsRequest(
        symbol_or_symbols=symbols,
        timeframe=TimeFrame.Minute,
        start=now - timedelta(days=lookback_days),
        end=now,
        feed=DataFeed.IEX,
    )))
    if frame.empty:
        return frame
    clock = frame["timestamp"].dt.tz_convert(NY)
    minute = clock.dt.hour * 60 + clock.dt.minute
    return frame[(minute >= 570) & (minute < 960)].copy().reset_index(drop=True)


def iex_latest(client: StockHistoricalDataClient, symbols: list[str] | None = None):
    symbols = symbols or WATCHLIST
    trades = client.get_stock_latest_trade(StockLatestTradeRequest(
        symbol_or_symbols=symbols, feed=DataFeed.IEX,
    ))
    quotes = client.get_stock_latest_quote(StockLatestQuoteRequest(
        symbol_or_symbols=symbols, feed=DataFeed.IEX,
    ))
    return trades, quotes
