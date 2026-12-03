import unittest

import numpy as np

from backtest_watch_pool import candidate_orders, latest_prior_pool_day


class WatchPoolTests(unittest.TestCase):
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
