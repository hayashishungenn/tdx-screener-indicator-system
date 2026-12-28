"""R1-FIX regression tests for weekly pool and shared PIT helpers."""
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np

_WEEKLY_DIR = Path(__file__).resolve().parents[1]
if str(_WEEKLY_DIR) not in sys.path:
    sys.path.insert(0, str(_WEEKLY_DIR))

from pit import load_latest_share_capital, load_share_capital_series
from weekly_pool import intraday_green, oversold_score, scan


def _weekdays_ending(end, count):
    days = []
    cur = date(int(str(end)[:4]), int(str(end)[4:6]), int(str(end)[6:8]))
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(int(cur.strftime("%Y%m%d")))
        cur -= timedelta(days=1)
    return sorted(days)


def make_raw_only_scan_db(asof):
    days = _weekdays_ending(asof, 320)
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE trading_calendar(date INTEGER PRIMARY KEY, is_trading INTEGER);
        CREATE TABLE daily_prices(symbol TEXT, date INTEGER, open_raw INTEGER, high_raw INTEGER,
            low_raw INTEGER, close_raw INTEGER, amount_yuan REAL, volume_shares INTEGER);
        CREATE TABLE stocks(symbol TEXT, code TEXT, name TEXT, board TEXT, active_status TEXT);
        CREATE TABLE share_capital(symbol TEXT, date INTEGER, float_a_shares INTEGER,
            total_shares INTEGER, source TEXT);
        CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER, f242 REAL, f314 REAL);
        CREATE TABLE adjust_events(symbol TEXT, date INTEGER, source TEXT, seq INTEGER,
            m_factor REAL, c_amount REAL);
    """)
    con.executemany("INSERT INTO trading_calendar VALUES(?,1)", [(d,) for d in days])
    for i in range(50):
        sym = f"sh600{i:03d}"
        con.execute("INSERT INTO stocks VALUES(?,?,?,?,?)", (sym, sym[2:], "测试", "SH_MAIN", "active"))
        con.execute("INSERT INTO share_capital VALUES(?,?,?,?,?)", (sym, 20260101, 100_000_000, 100_000_000, "gbbq"))
        con.execute("INSERT INTO share_capital VALUES(?,?,?,?,?)", (sym, 20260201, 0, 100_000_000, "gbbq"))
        con.execute("INSERT INTO share_capital VALUES(?,?,?,?,?)", (sym, 20251231, 90_000_000, 90_000_000, "gpcw"))
        con.execute("INSERT INTO financials VALUES(?,?,?,?,?)", (sym, 20251231, 20260430, 50000, 260428.0))
        for d in days:
            con.execute("INSERT INTO daily_prices VALUES(?,?,?,?,?,?,?,?)",
                        (sym, d, 2000, 2000, 2000, 2000, 100_000_000, 1_000_000))
    con.commit()
    return con


class R1WeeklyFixTests(unittest.TestCase):
    def test_oversold_green_uses_raw_same_unit_after_split(self):
        # 10送10 ex-date, scale=2: adjusted close 20.00 vs raw open 10.50 was
        # the old bug (green=True, +20 spurious points). Raw close 10.00 <
        # raw open 10.50 must make turn/lift false.
        c = np.array([20.0] * 6 + [22.0])
        o_raw = np.array([10.0] * 6 + [10.50])
        c_raw = np.array([10.0] * 6 + [10.00])
        volumes = np.array([100.0] * 6 + [100.0])
        points, turn, lift = oversold_score(c, o_raw, c_raw, volumes,
                                            mom=0.0, twice=False, rs=30.0, dev=-20.0)
        self.assertFalse(intraday_green(c_raw[-1], o_raw[-1]))
        self.assertFalse(turn)
        self.assertFalse(lift)
        self.assertAlmostEqual(points, 30.0, places=9)  # clip(45-30,0,25)=15 + clip(20,0,15)=15
        # A true same-unit green candle still earns both components.
        c_raw_green = np.array([10.0] * 6 + [11.00])
        points_g, turn_g, lift_g = oversold_score(c, o_raw, c_raw_green, volumes,
                                                  mom=0.0, twice=False, rs=30.0, dev=-20.0)
        self.assertTrue(turn_g and lift_g)
        self.assertAlmostEqual(points_g, 50.0, places=9)

    def test_load_prices_works_on_raw_only_schema(self):
        asof = 20261225
        con = make_raw_only_scan_db(asof)
        with tempfile.TemporaryDirectory() as tmp:
            margin = Path(tmp) / "margin.csv"
            lines = ["date,symbol"] + [f"{asof},sh600{i:03d}" for i in range(50)]
            margin.write_text("\n".join(lines) + "\n", encoding="utf-8")
            args = SimpleNamespace(mode="weekly", board="main", asof=asof, margin=margin,
                                   calendar=None, limit=50, cap=300, holders=120000)
            selected = scan(con, args)
        self.assertEqual(len(selected), 50)
        con.close()

    def test_share_capital_pit_ignores_zero_and_unreported_gpcw(self):
        con = sqlite3.connect(":memory:")
        con.executescript("""
            CREATE TABLE share_capital(symbol TEXT, date INTEGER, float_a_shares INTEGER,
                total_shares INTEGER, source TEXT);
            CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER, f314 REAL);
        """)
        con.executemany("INSERT INTO share_capital VALUES(?,?,?,?,?)", [
            ("a", 20250101, 50_000_000, 60_000_000, "gbbq"),
            ("a", 20250201, 0, 60_000_000, "gbbq"),
            ("a", 20251231, 80_000_000, 90_000_000, "gpcw"),
        ])
        con.execute("INSERT INTO financials VALUES('a',20251231,20260430,260428.0)")
        con.commit()
        before = load_latest_share_capital(con, 20260301, allow_gpcw=True)
        self.assertEqual(before["a"]["date"], 20250101)
        self.assertEqual(before["a"]["float_a_shares"], 50_000_000)
        after = load_latest_share_capital(con, 20260501, allow_gpcw=True)
        self.assertEqual(after["a"]["source"], "gpcw")
        self.assertEqual(after["a"]["float_a_shares"], 80_000_000)
        default = load_latest_share_capital(con, 20260501)
        self.assertEqual(default["a"]["float_a_shares"], 50_000_000)
        series = load_share_capital_series(con, 20260501, allow_gpcw=True)
        self.assertEqual([r["source"] for r in series["a"]], ["gbbq", "gpcw"])
        con.close()


if __name__ == "__main__":
    unittest.main()
