import json
import threading
from datetime import datetime, timezone

import pandas as pd
from alpaca.common.exceptions import APIError
from alpaca.data.historical import StockHistoricalDataClient
from requests.exceptions import RequestException

from config import credentials
from indicators import all_daily_indicators
from main import describe_error
from market_data import NY, daily_sip_bars, iex_latest, iex_minute_bars
from scanner import scan_candidates
from scoring import score_groups
from strategies import intraday_signals
from universe import all_daily_symbols, load_universe


def _records(frame: pd.DataFrame) -> list[dict]:
    return json.loads(frame.to_json(orient="records")) if not frame.empty else []


class MarketMonitor:
    def __init__(self):
        key, secret = credentials()
        self.client = StockHistoricalDataClient(key, secret)
        self.config = load_universe()
        self.settings = self.config["settings"]
        self._lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        self._stop = threading.Event()
        self._metrics = pd.DataFrame()
        self._minutes = pd.DataFrame()
        self._intraday_symbols = []
        self._state = {
            "status": "loading", "updated_at": None, "daily_updated_at": None,
            "intraday_updated_at": None, "errors": {}, "market": [], "groups": [],
            "scanner": [], "intraday": [], "coverage": {},
            "sources": {
                "daily": "Alpaca SIP historical bars (completed sessions; 20-minute safety window)",
                "intraday": "Alpaca IEX latest events and 1-minute bars (IEX exchange only)",
            },
        }

    def snapshot(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self._state))

    def refresh_daily(self) -> None:
        if not self._refresh_lock.acquire(blocking=False):
            return
        try:
            now = datetime.now(timezone.utc)
            bars = daily_sip_bars(self.client, now, all_daily_symbols(self.config))
            metrics = all_daily_indicators(bars)
            groups = score_groups(metrics, self.config)
            scanner = scan_candidates(metrics, self.config)
            wanted = scanner[scanner["category"] != "Weakening"]["symbol"].drop_duplicates().tolist() if not scanner.empty else []
            if len(wanted) < self.settings["max_intraday_symbols"]:
                liquid = metrics[metrics["symbol"].isin(self.config["stocks"])].sort_values("average_dollar_volume20", ascending=False)
                wanted.extend(symbol for symbol in liquid["symbol"] if symbol not in wanted)
            wanted = wanted[:self.settings["max_intraday_symbols"]]
            if wanted != self._intraday_symbols:
                self._minutes = pd.DataFrame()
            self._intraday_symbols = wanted
            market = metrics[metrics["symbol"].isin(["SPY", "QQQ"])]
            missing = sorted(set(all_daily_symbols(self.config)) - set(metrics.get("symbol", [])))
            stamp = now.isoformat()
            with self._lock:
                self._metrics = metrics
                self._state.update({
                    "status": "ready", "updated_at": stamp, "daily_updated_at": stamp,
                    "market": _records(market), "groups": _records(groups),
                    "scanner": _records(scanner),
                    "coverage": {"configured": len(all_daily_symbols(self.config)), "calculated": len(metrics), "missing": missing},
                })
                self._state["errors"].pop("daily", None)
        except (APIError, RequestException, ValueError, KeyError) as error:
            with self._lock:
                self._state["status"] = "degraded"
                self._state["errors"]["daily"] = describe_error(error)
        finally:
            self._refresh_lock.release()

    def refresh_intraday(self) -> None:
        symbols = list(self._intraday_symbols)
        if not symbols:
            return
        now = datetime.now(timezone.utc)
        errors = []
        try:
            fresh = iex_minute_bars(self.client, now, symbols, 21 if self._minutes.empty else 2)
            if not fresh.empty:
                self._minutes = pd.concat([self._minutes, fresh]).drop_duplicates(["symbol", "timestamp"], keep="last")
                cutoff = pd.Timestamp(now - pd.Timedelta(days=21))
                self._minutes = self._minutes[self._minutes["timestamp"] >= cutoff].reset_index(drop=True)
        except (APIError, RequestException, ValueError) as error:
            errors.append("分钟线：" + describe_error(error))
        trades, quotes = {}, {}
        try:
            trades, quotes = iex_latest(self.client, symbols)
        except (APIError, RequestException, ValueError) as error:
            errors.append("最新成交/报价：" + describe_error(error))
        intraday = intraday_signals(self._minutes, trades, quotes, now, symbols)
        stamp = now.isoformat()
        with self._lock:
            self._state["intraday"] = _records(intraday)
            self._state["intraday_updated_at"] = stamp
            self._state["updated_at"] = stamp
            if errors:
                self._state["errors"]["intraday"] = "；".join(errors)
                self._state["status"] = "degraded"
            else:
                self._state["errors"].pop("intraday", None)
                if "daily" not in self._state["errors"]:
                    self._state["status"] = "ready"

    def start(self) -> None:
        threading.Thread(target=self._run, name="market-monitor", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        next_daily = next_intraday = 0.0
        while not self._stop.is_set():
            now = datetime.now(timezone.utc).timestamp()
            if now >= next_daily:
                self.refresh_daily()
                next_daily = now + self.settings["daily_refresh_seconds"]
            if now >= next_intraday:
                self.refresh_intraday()
                next_intraday = now + self.settings["intraday_refresh_seconds"]
            self._stop.wait(1)


def market_is_open(now: datetime | None = None) -> bool:
    now = (now or datetime.now(timezone.utc)).astimezone(NY)
    return now.weekday() < 5 and (now.hour, now.minute) >= (9, 30) and (now.hour, now.minute) < (16, 0)
