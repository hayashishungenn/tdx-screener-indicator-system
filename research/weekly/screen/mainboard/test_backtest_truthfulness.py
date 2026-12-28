import sqlite3
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from backtest_truthfulness import nav_series, truncate_db
import simulate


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

    def test_partial_pending_batch_keeps_marking_to_market(self):
        calendar = [20261218, 20261221, 20261222, 20261223, 20261224]
        df = pd.DataFrame([
            trade(20261218, "a", 0, 20261221, 20261223, 10.0, status="到期"),
            trade(20261218, "b", 0, 20261221, None, None, status="待退出"),
        ])
        quotes = {20261218: {
            "a": {20261221: quote(100, 100), 20261222: quote(100, 100),
                  20261223: quote(100, 110), 20261224: quote(110, 110)},
            "b": {20261221: quote(100, 100), 20261222: quote(90, 90),
                  20261223: quote(90, 90), 20261224: quote(81, 81)},
        }}
        nav = nav_series(df, quotes, calendar, 20261218, 20261224, 0)
        self.assertAlmostEqual(nav.loc[20261223], 1.0)
        self.assertAlmostEqual(nav.loc[20261224], 0.955)


class TruncateDbTests(unittest.TestCase):
    def test_truncated_raw_prefix_matches_full_causal_adjustment(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "full.db"
            con = sqlite3.connect(path)
            con.execute("CREATE TABLE trading_calendar(date INTEGER PRIMARY KEY, is_trading INTEGER)")
            con.executemany("INSERT INTO trading_calendar VALUES(?,1)", [(1,), (2,), (3,), (4,)])
            con.execute("""CREATE TABLE daily_prices(symbol TEXT, date INTEGER,
                open_raw INTEGER, high_raw INTEGER, low_raw INTEGER, close_raw INTEGER,
                open_qfq INTEGER, high_qfq INTEGER, low_qfq INTEGER, close_qfq INTEGER,
                volume_shares INTEGER)""")
            rows = [
                ("a", 1, 2000, 2000, 2000, 2000),
                ("a", 2, 2100, 2150, 2050, 2100),
                ("a", 3, 1100, 1150, 1080, 1100),
                ("a", 4, 1200, 1250, 1180, 1200),
            ]
            con.executemany("INSERT INTO daily_prices VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                            [(r[0], r[1], r[2], r[3], r[4], r[5], -1, -1, -1, -1, 1000)
                             for r in rows])
            con.execute("""CREATE TABLE adjust_events(symbol TEXT, date INTEGER, source TEXT,
                seq INTEGER, m_factor REAL, c_amount REAL)""")
            con.execute("INSERT INTO adjust_events VALUES('a',3,'test',0,2.0,0.0)")
            con.execute("INSERT INTO adjust_events VALUES('a',4,'test',0,1.0,50.0)")
            con.commit()
            full = dict(simulate.load_quotes(con, "a", 1, 3))
            cut = truncate_db(con, ["a"], 3, str(Path(tmp) / "cut.db"))
            try:
                prefix = dict(simulate.load_quotes(cut, "a", 1, 3))
            finally:
                cut.close()
                con.close()
            self.assertEqual(full, prefix)
            self.assertAlmostEqual(full[3][2], 2200.0)


if __name__ == "__main__":
    unittest.main()
