import unittest

import numpy as np
import pandas as pd

from backtest_truthfulness import nav_series


def quote(open_, close):
    return (open_, max(open_, close), close, open_, close, min(open_, close), open_, min(open_, close))


def trade(signal, symbol, take_profit, entry, exit_day, net_pct, status="到期", included=1):
    return dict(signal=signal, symbol=symbol, take_profit=take_profit, included=included,
                entry=entry, exit=exit_day, status=status, net_pct=net_pct)


class NavSeriesTests(unittest.TestCase):
    def test_weekend_exit_keeps_last_trading_day_nav_across_month_end(self):
        calendar = [20260226, 20260227, 20260302]
        df = pd.DataFrame([trade(20260226, "a", 0, 20260227, 20260228, 10.0, status="顺延")])
        quotes = {20260226: {"a": {20260227: quote(100, 110), 20260302: quote(120, 125)}}}
        nav = nav_series(df, quotes, calendar, 20260226, 20260302, 0)
        np.testing.assert_allclose(nav.to_numpy(), [1.0, 1.1, 1.1])
        self.assertTrue(nav.is_monotonic_increasing)

    def test_holiday_exit_not_subtracting_calendar_day(self):
        calendar = [20260930, 20261009, 20261012]
        df = pd.DataFrame([trade(20260930, "a", 0, 20261009, 20261010, 5.0, status="顺延")])
        quotes = {20260930: {"a": {20261009: quote(100, 102), 20261012: quote(103, 106)}}}
        nav = nav_series(df, quotes, calendar, 20260930, 20261012, 0)
        np.testing.assert_allclose(nav.to_numpy(), [1.0, 1.02, 1.02])
        self.assertTrue((np.diff(nav.to_numpy()) >= 0).all())

    def test_non_trading_exit_releases_before_next_batch_entry(self):
        calendar = [20260226, 20260227, 20260302, 20260303]
        df = pd.DataFrame([
            trade(20260226, "a", 0, 20260227, 20260228, 10.0, status="顺延"),
            trade(20260227, "b", 0, 20260302, 20260303, 5.0),
        ])
        quotes = {
            20260226: {"a": {20260227: quote(100, 110), 20260302: quote(120, 125)}},
            20260227: {"b": {20260302: quote(200, 204), 20260303: quote(205, 210)}},
        }
        nav = nav_series(df, quotes, calendar, 20260226, 20260303, 0)
        # a 于 2/27 收 1.10；3/2 用最后有效净值 1.10 释放后 b 开盘入 204/200=1.02 → 1.122；
        # 3/3 b 到期净 5% → 1.10 * 1.05 = 1.155。
        np.testing.assert_allclose(nav.to_numpy(), [1.0, 1.1, 1.122, 1.155])

    def test_normal_trading_exit_and_empty_positions(self):
        calendar = [20260105, 20260106, 20260107]
        empty = pd.DataFrame(columns=["signal", "symbol", "take_profit", "included", "entry",
                                      "exit", "status", "net_pct"])
        nav = nav_series(empty, {}, calendar, 20260105, 20260107, 0)
        np.testing.assert_allclose(nav.to_numpy(), [1.0, 1.0, 1.0])
        df = pd.DataFrame([trade(20260105, "a", 0, 20260106, 20260107, 10.0)])
        quotes = {20260105: {"a": {20260106: quote(100, 105), 20260107: quote(106, 112)}}}
        nav = nav_series(df, quotes, calendar, 20260105, 20260107, 0)
        np.testing.assert_allclose(nav.to_numpy(), [1.0, 1.05, 1.10])

    def test_pending_exit_beyond_window_marks_to_market_without_regression(self):
        calendar = [20260105, 20260106, 20260107]
        df = pd.DataFrame([trade(20260105, "a", 0, 20260106, 20260108, None, status="待退出")])
        quotes = {20260105: {"a": {20260106: quote(100, 105), 20260107: quote(104, 104)}}}
        nav = nav_series(df, quotes, calendar, 20260105, 20260107, 0)
        np.testing.assert_allclose(nav.to_numpy(), [1.0, 1.05, 1.04])
        self.assertTrue((nav.to_numpy() > 0).all())


if __name__ == "__main__":
    unittest.main()
