import sqlite3
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from backtest_v21 import evaluate_formula, profit_history, variable_count
from backtest_v22_portfolio import simulate
from backtest_v23_portfolio import price_top_exit_dates
from tdx_engine import build_func_table, fn_barslast


class V23Tests(unittest.TestCase):
    def test_raw_daily_price_labels_require_new_extreme_and_exclude_zero(self):
        path = next((Path(__file__).resolve().parents[1] / "formulas").glob("01_*.txt"))
        _, marker, tail = path.read_text(encoding="utf-8-sig").partition("PT_OK:=")
        high = np.array([12] * 19 + [12.11, 13.33, 13.22, 14.00])[:, None]
        low = np.array([6] * 19 + [5.55, 4.22, 4.33, 4.00])[:, None]
        shape = high.shape
        age = np.arange(1, len(high) + 1)[:, None]
        base = {"HIGH": high, "LOW": low, "CLOSE": low, "VOL": np.ones(shape), "PERIOD": 5, "TQFLAG": 0}
        funcs = build_func_table(shape, ["600001"], [""], age)
        env, labels = evaluate_formula(path, base, funcs, shape, source=marker + tail)
        self.assertEqual({name: np.flatnonzero(values).tolist() for name, values in labels.items()},
                         {"▼对子顶卖出": [19], "▼豹子顶卖出": [20], "对子底": [20], "豹子底": [19]})
        np.testing.assert_array_equal(np.flatnonzero(env["PT_SELL"]), [19, 20])
        _, adjusted = evaluate_formula(path, {**base, "TQFLAG": 1}, funcs, shape, source=marker + tail)
        self.assertFalse(any(np.any(values) for values in adjusted.values()))

    def test_hard_top_ignores_earlier_signal_and_waits_for_sellable_open(self):
        calendar = np.arange(1, 10)
        # Session 5 is a suspension and session 6 is locked at limit down.
        stock = {
            "day": np.array([0, 1, 2, 3, 5, 6, 7, 8]),
            "dates": np.array([1, 2, 3, 4, 6, 7, 8, 9]),
            "down": np.array([False, False, False, False, True, False, False, False]),
        }
        # The top on entry day 4 counts; the top on day 2 does not.
        result = price_top_exit_dates(stock, calendar, np.array([3, 4, 7, 9]), np.array([2, 4, 8]))
        np.testing.assert_allclose(result, [7, 7, 9, np.nan])

    def test_hard_top_blocks_rebuy_at_the_exit_open(self):
        class Prices:
            def at(self, symbol, date, *, opening, exact=False):
                return 100

        decisions = pd.DataFrame([
            ("a", 1, 2, 3, True, -30),
            ("a", 2, 3, 4, False, -30),
            ("b", 2, 3, 4, False, -20),
        ], columns=["symbol", "signal_date", "entry_date", "sell_any_exit",
                    "block_reentry_on_exit", "bias_value"])
        _, trades = simulate(Prices(), np.array([1, 2, 3, 4]), decisions, 1, "deepest")
        self.assertEqual(trades.symbol.tolist(), ["a", "b"])

    def test_net_profit_uses_only_the_latest_available_period(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE financials(symbol,avail_date,report_date,f184,f096,f095,f097)")
            db.executemany("INSERT INTO financials VALUES (?,?,?,?,?,?,?)", [
                ("s", 20230430, 20230331, 15, -30, 50, 80),
                ("s", 20240429, 20240331, 0, 0, 95, 75),
                ("s", 20240701, 20230630, 90, 100, 150, 50),
                ("s", 20250430, 20250331, 30, None, 90, None),
            ])
            dates = np.array([20230429, 20240428, 20240429, 20240701, 20250430])
            _, _, net, derived = profit_history(db, "s", dates, 20250430, include_net=True)
        np.testing.assert_allclose(net, [np.nan, -30, 0, 0, np.nan])
        np.testing.assert_allclose(derived, [np.nan, -30, 20, 20, np.nan])

    def test_variable_count_allows_first_breach_after_each_new_anchor(self):
        anchors = np.array([0, 1, 0, 0, 0, 1, 0, 0])[:, None]
        breach = np.array([0, 0, 0, 1, 1, 0, 1, 1])[:, None]
        ages = fn_barslast(anchors)
        actual = (breach > 0) & (variable_count(breach, ages) == 1)
        np.testing.assert_array_equal(np.flatnonzero(actual), [3, 6])
        values = np.array([[0, 1], [1, 1], [0, 1], [1, 0]])
        lengths = np.array([[np.nan, 0], [1, 1], [2, 2], [0, 3]])
        np.testing.assert_array_equal(variable_count(values, lengths), [[0, 1], [1, 1], [1, 2], [2, 2]])

    def test_portfolio_rank_uses_signal_day_amount_or_distance(self):
        class Prices:
            def at(self, symbol, date, *, opening, exact=False):
                return 100

        orders = pd.DataFrame([
            ("a", -31, 200),
            ("b", -20, 100),
            ("c", -15, 300),
        ], columns=("symbol", "bias_value", "signal_amount")).assign(
            signal_date=1, entry_date=2, sell_any_exit=3,
        )
        for rank, symbol in (("deepest", "a"), ("moderate", "b"), ("high_amount", "c")):
            with self.subTest(rank=rank):
                _, trades = simulate(Prices(), np.array([1, 2, 3]), orders, 1, rank)
                self.assertEqual(trades["symbol"].tolist(), [symbol])


if __name__ == "__main__":
    unittest.main()
