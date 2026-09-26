import json
from pathlib import Path


ROOT = Path(__file__).parent


def load_universe(path: Path | None = None) -> dict:
    config = json.loads((path or ROOT / "universe.json").read_text(encoding="utf-8"))
    stocks = {}
    for theme, definition in config["themes"].items():
        symbols = definition["symbols"]
        if not 10 <= len(symbols) <= 50:
            raise ValueError(f"主题 {theme} 必须配置 10~50 只股票")
        for symbol in symbols:
            stock = stocks.setdefault(symbol, {
                "symbol": symbol,
                "primary_sector": definition["primary_sector"],
                "sub_industry": definition["sub_industry"],
                "theme_tags": [],
            })
            if theme not in stock["theme_tags"]:
                stock["theme_tags"].append(theme)
    for symbol, values in config.get("stock_overrides", {}).items():
        stock = stocks.setdefault(symbol, {"symbol": symbol, "theme_tags": []})
        stock.update({key: value for key, value in values.items() if key != "theme_tags"})
        stock["theme_tags"] = list(dict.fromkeys([*stock["theme_tags"], *values.get("theme_tags", [])]))
    config["stocks"] = stocks
    return config


def all_daily_symbols(config: dict) -> list[str]:
    return list(dict.fromkeys(["SPY", "QQQ", *config["sector_etfs"], *config["stocks"]]))


def theme_members(config: dict, theme: str) -> list[str]:
    return list(config["themes"][theme]["symbols"])
