import unittest

import numpy as np
import pandas as pd

from backtest_external_entries import EXTERNAL, archived_formulas, baseline_orders, execution, external_signals


class ExternalEntryTests(unittest.TestCase):
    def test_branch_uses_the_rank_fields_from_its_parent_signal(self):
        ledger = pd.DataFrame([
            ("XG1", "a", 1, 2, "filled", -18.0, 50_000_000),
            ("XG1:S_B3", "a", 1, 2, "filled", np.nan, np.nan),
        ], columns=["strategy", "symbol", "signal_date", "entry_date", "entry_state",
                    "bias_value", "signal_amount"])
        branch = baseline_orders(ledger).iloc[1]
        self.assertEqual((branch.bias_value, branch.signal_amount), (-18.0, 50_000_000))
        with self.assertRaisesRegex(ValueError, "missing its parent XG1 rank"):
            baseline_orders(ledger.iloc[1:])

    def test_archived_signals_do_not_change_when_future_bars_are_added(self):
        close = np.r_[np.full(65, 100.0), 92, 84, 76, 70, 74, 77, 85, 85, 90]
        opening = close * np.where(np.arange(len(close)) == 69, 0.98, 1.01)
        bars = np.column_stack((opening, np.maximum(opening, close) + 1,
                                np.minimum(opening, close) - 1, close))

        def stock(size):
            return {"price": bars[:size], "dates": np.arange(size), "age": np.arange(size),
                    "volume": np.full(size, 3_000_000), "amount": np.full(size, 60_000_000),
                    "proxy": np.zeros(size, dtype=bool), "code": "600001", "name": "fixture"}

        formulas = archived_formulas()
        prefix = external_signals([stock(70)], formulas)
        full = external_signals([stock(len(close))], formulas)
        self.assertEqual(tuple(full), EXTERNAL)
        for name in EXTERNAL:
            np.testing.assert_array_equal(prefix[name], full[name][:70])
        self.assertTrue(prefix["XG_BIAS3"][69, 0])

    def test_top_applies_to_external_entries_even_if_exit_is_already_due(self):
        calendar = np.arange(1, 10)
        stock = {"dates": np.array([1, 2, 3, 4, 6, 7, 8, 9]),
                 "day": np.array([0, 1, 2, 3, 5, 6, 7, 8]),
                 "down": np.array([False, False, False, False, True, False, False, False])}
        chart, sell, blocked = execution(stock, calendar, np.array([1, 3, 6]),
                                         np.array([2, 4, 8]), np.array([1, 4]))
        np.testing.assert_array_equal(chart, [3, 7, 9])
        np.testing.assert_array_equal(sell, [3, 7, 9])
        np.testing.assert_array_equal(blocked, [False, True, False])
