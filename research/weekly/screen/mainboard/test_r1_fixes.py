"""R1-FIX-3/5 regression tests for mainboard strategy and truthfulness."""
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import pandas as pd

import backtest_truthfulness as bt
import strategy


def _weekdays_ending(end, count):
    days = []
    cur = date(int(str(end)[:4]), int(str(end)[4:6]), int(str(end)[6:8]))
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(int(cur.strftime("%Y%m%d")))
        cur -= timedelta(days=1)
    return sorted(days)


class _FakeChan:
    def analyze(self, bars, tf):
        n = len(bars)
        return dict(trend="盘整", active_pos="中枢上方", active_zs=None, bis=[], segs=[], zs=[],
                    zs_seg=[], bp=[], dif=[0.0] * n, dea=[0.0] * n, hist=[0.0] * n)


class R1MainboardFixTests(unittest.TestCase):
    def test_connect_ro_enforces_query_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ro.db"
            con = sqlite3.connect(path)
            con.execute("CREATE TABLE t(x INTEGER)")
            con.commit()
            con.close()
            ro = bt.connect_ro(path)
            try:
                self.assertEqual(ro.execute("PRAGMA query_only").fetchone()[0], 1)
                with self.assertRaises(sqlite3.OperationalError):
                    ro.execute("INSERT INTO t VALUES(1)")
            finally:
                ro.close()

    def test_split_nav_end_respects_pending(self):
        df = pd.DataFrame([
            dict(included=1, status="到期", exit=20260612),
            dict(included=1, status="待退出", exit=None),
        ])
        self.assertEqual(bt.split_nav_end(df, None, 20261225), 20261225)
        done = pd.DataFrame([dict(included=1, status="到期", exit=20260612)])
        self.assertEqual(bt.split_nav_end(done, None, 20261225), 20260612)

    def test_execution_alignment_skips_suspended_bars_without_crash(self):
        q = {
            "sh600001": {20261221: (10, 11, 10.5, 1000, 1050, 990, 1000, 990),
                         20261222: (10.5, 11, 10.8, 1050, 1080, 1040, 1050, 1040),
                         20261223: (10.8, 11.2, 11.0, 1080, 1100, 1070, 1080, 1070)},
            "sh600002": {20261222: (10.0, 10.5, 10.2, 1000, 1020, 990, 1000, 990)},
            "sh600003": {20261221: (10.0, 10.5, 10.2, 1000, 1020, 990, 1000, 990),
                         20261223: (10.2, 10.4, 10.3, 1020, 1030, 1010, 1020, 1010)},
            "sh600004": {20261221: (10.0, 10.5, 10.2, 1000, 1020, 990, 1000, 990),
                         20261222: (10.2, 10.6, 10.4, 1020, 1040, 1010, 1020, 1010)},
        }
        df = pd.DataFrame([
            dict(take_profit=0, status="未买入", reason="停牌/无行情"),
            dict(take_profit=10, status="止盈", reason="止盈"),
        ])
        rows, counts = bt.execution_alignment_rows(
            df, ["sh600001", "sh600002", "sh600003", "sh600004"], q, 20261218,
            [20261221, 20261222, 20261223],
            {"sh600001": 1000, "sh600002": 1000, "sh600003": 1000, "sh600004": 1000})
        self.assertEqual(counts["observed"], 3)
        self.assertEqual(counts["missing_entry"], 1)
        self.assertEqual(counts["missing_exit"], 1)
        self.assertEqual(counts["missing_day2"], 1)
        notes = " ".join(str(r[2]) for r in rows)
        self.assertNotIn("sh600", notes)
        self.assertIn("安全跳过", notes)

    def test_latest_share_capital_filters_zero_and_gpcw(self):
        con = sqlite3.connect(":memory:")
        con.executescript("""
            CREATE TABLE share_capital(symbol TEXT, date INTEGER, float_a_shares INTEGER,
                total_shares INTEGER, source TEXT);
            CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER, f314 REAL);
        """)
        con.executemany("INSERT INTO share_capital VALUES(?,?,?,?,?)", [
            ("sh600000", 20260101, 50_000_000, 60_000_000, "gbbq"),
            ("sh600000", 20260201, 0, 60_000_000, "gbbq"),
            ("sh600000", 20251231, 80_000_000, 90_000_000, "gpcw"),
        ])
        con.execute("INSERT INTO financials VALUES('sh600000',20251231,20260430,260428.0)")
        con.commit()
        row = strategy.latest_share_capital(con, "sh600000", 20260301)
        self.assertEqual(row["float_a_shares"], 50_000_000)
        self.assertEqual(row["date"], 20260101)
        con.close()

    def test_candidates_keeps_stock_when_latest_share_row_is_zero(self):
        end = 20261225
        days = _weekdays_ending(end, 320)
        con = sqlite3.connect(":memory:")
        con.executescript("""
            CREATE TABLE trading_calendar(date INTEGER PRIMARY KEY, is_trading INTEGER);
            CREATE TABLE daily_prices(symbol TEXT, date INTEGER, open_raw INTEGER, high_raw INTEGER,
                low_raw INTEGER, close_raw INTEGER, volume_shares INTEGER, amount_yuan REAL);
            CREATE TABLE adjust_events(symbol TEXT, date INTEGER, source TEXT, seq INTEGER,
                m_factor REAL, c_amount REAL);
            CREATE TABLE stocks(symbol TEXT, code TEXT, name TEXT, board TEXT, active_status TEXT);
            CREATE TABLE share_capital(symbol TEXT, date INTEGER, float_a_shares INTEGER,
                total_shares INTEGER, source TEXT);
            CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER,
                f314 REAL, f242 REAL);
        """)
        con.executemany("INSERT INTO trading_calendar VALUES(?,1)", [(d,) for d in days])
        con.execute("INSERT INTO stocks VALUES('sh600000','600000','测试','SH_MAIN','active')")
        con.executemany("INSERT INTO share_capital VALUES(?,?,?,?,?)", [
            ("sh600000", 20260101, 50_000_000, 60_000_000, "gbbq"),
            ("sh600000", 20260201, 0, 60_000_000, "gbbq"),
            ("sh600000", 20251231, 80_000_000, 90_000_000, "gpcw"),
        ])
        con.execute("INSERT INTO financials VALUES('sh600000',20251231,20260430,260428.0,50000.0)")
        for d in days:
            con.execute("INSERT INTO daily_prices VALUES(?,?,?,?,?,?,?,?)",
                        ("sh600000", d, 1000, 1005, 995, 1000, 1000, 100_000_000.0))
        con.commit()
        con.row_factory = sqlite3.Row
        wave = dict(status="impulse_abc", main=dict(up=True, end_date=str(end)))
        with mock.patch.object(strategy.sw, "strict_wave", return_value=wave):
            got = list(strategy.candidates(con, end, {"sh600000"}, _FakeChan()))
        self.assertEqual(len(got), 1)
        self.assertGreater(got[0]["float_yuan"], 0)
        con.close()


if __name__ == "__main__":
    unittest.main()
