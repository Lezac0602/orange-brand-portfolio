import unittest

import pandas as pd

from scanner import scan_candidates
from scoring import score_groups
from universe import load_universe


class DynamicMonitorTest(unittest.TestCase):
    def test_universe_scores_and_scanner(self):
        config = load_universe()
        self.assertTrue(all(10 <= len(theme["symbols"]) <= 50 for theme in config["themes"].values()))
        symbols = ["SPY", "XLK", "NVDA", "AMD", "AVGO", "QCOM", "MU", "MRVL", "INTC", "ARM", "TSM", "ASML"]
        rows = []
        for symbol in symbols:
            rows.append({
                "symbol": symbol, "close": 100, "return1_pct": 1, "return20_pct": 10,
                "return60_pct": 18, "return120_pct": 24, "rs20_pct": 6, "rs60_pct": 8,
                "above_ma20": True, "above_ma50": True, "above_ma200": True,
                "new_high20": True, "new_low20": False, "position52_pct": 95,
                "atr14_pct": 2, "rv20_pct": 25, "volume_trend": 1.2,
                "average_dollar_volume20": 100_000_000, "watch_score": 10, "ma20_rising": True,
            })
        metrics = pd.DataFrame(rows)
        groups = score_groups(metrics, config)
        semiconductor = groups[groups["name"] == "Semiconductor"].iloc[0]
        self.assertEqual(semiconductor["member_count"], 10)
        self.assertGreater(semiconductor["cycle_score"], 70)
        scanner = scan_candidates(metrics, config)
        self.assertIn("Momentum", set(scanner["category"]))
        self.assertIn("Breakout", set(scanner["category"]))


if __name__ == "__main__":
    unittest.main()
