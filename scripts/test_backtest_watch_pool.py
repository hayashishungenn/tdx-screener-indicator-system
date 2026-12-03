import unittest

import numpy as np
import pandas as pd

from backtest_v22_portfolio import paper_fee, paper_shares, simulate
from backtest_watch_pool import candidate_orders, latest_prior_pool_day


class WatchPoolTests(unittest.TestCase):
    def test_paper_lot_budget_and_historical_stamp_duty(self):
        self.assertEqual(paper_shares(20_000, 200), 0)
        self.assertEqual(paper_shares(20_005, 200), 0)
        self.assertEqual(paper_shares(20_010, 200), 100)
        self.assertEqual(paper_shares(8, 0.02), 100)
        self.assertAlmostEqual(paper_fee(10_000, 20230825, True), 15)
        self.assertAlmostEqual(paper_fee(10_000, 20230828, True), 10)

    def test_paper_portfolio_can_stay_flat_and_caps_positions(self):
        class Prices:
            def at(self, symbol, date, *, opening, exact=False):
                return 200 if symbol == "too_expensive" else 25

            def raw_open(self, symbol, date):
                return self.at(symbol, date, opening=True)

        names = ["too_expensive", *"abcdef"]
        candidates = pd.DataFrame({"symbol": names, "signal_date": 20240102, "entry_date": 20240103,
                                   "sell_any_exit": 20240104, "bias_value": range(len(names))})
        dates = [20240102, 20240103, 20240104, 20240105]
        skipped = []
        nav, fills = simulate(Prices(), dates, candidates, 5, "deepest", paper_cash=100_000, rejections=skipped)
        self.assertEqual(nav.positions.to_list(), [0, 5, 0, 0])
        self.assertEqual(fills.symbol.to_list(), list("abcde"))
        self.assertTrue(fills.cost.eq(17_508.75).all())
        self.assertEqual([row[0] for row in skipped], ["too_expensive"])

    def test_pool_membership_does_not_use_same_day_or_future_selection(self):
        prior = latest_prior_pool_day(np.array([2, 3, 6, 7, 8]), np.array([3, 7]))
        np.testing.assert_array_equal(prior, [-1, -1, 3, 3, 7])

    def test_buy_uses_next_open_and_hard_top_waits_for_sellable_open(self):
        calendar = np.arange(1, 12)
        down = np.zeros(11, dtype=bool)
        down[6] = True
        stock = {"symbol": "a", "day": np.arange(11), "dates": calendar,
                 "up": np.zeros(11, dtype=bool), "down": down}
        pool = np.isin(calendar, [2, 5])
        sells = calendar == 9
        tops = calendar == 6
        result = candidate_orders(stock, calendar, np.array([1, 4, 8]), pool, sells, tops, np.zeros(11))
        np.testing.assert_allclose(result.pool_date, [np.nan, 2, 5])
        np.testing.assert_allclose(result.entry_date, [3, 6, 10])
        np.testing.assert_allclose(result.sell_any_exit, [8, 8, np.nan])
        self.assertEqual(result.block_reentry_on_exit.to_list(), [True, True, False])
