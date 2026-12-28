"""Causal truncation matrix: dividends, splits, rights, financials, capital, dates."""
import sqlite3
import sys
import unittest
from pathlib import Path

import numpy as np

_ROOT = Path(__file__).resolve().parents[2]
_HERE = Path(__file__).resolve().parent
for _p in (_ROOT, _HERE, _ROOT / "research", _ROOT / "research" / "weekly"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from adjustment import causal_adjust
from pit import load_latest_share_capital
from research.backtest.data import cap_arrays, load_stock_data, pit_fin_arrays


class CausalTruncationTests(unittest.TestCase):
    def test_cash_dividend_split_rights_and_future_event_prefix_invariance(self):
        dates = [20260101, 20260102, 20260103, 20260104, 20260105]
        o = [2000, 2000, 2000, 1000, 1010]
        h = [2010, 2010, 2010, 1010, 1020]
        l = [1990, 1990, 1990, 990, 1000]
        c = [2000, 2000, 2000, 1000, 1020]
        events = [(20260104, 2.0, 0.0), (20260106, 1.0, 50.0)]  # future event beyond last bar
        full = causal_adjust(dates, o, h, l, c, events)
        prefix = causal_adjust(dates[:4], o[:4], h[:4], l[:4], c[:4], events)
        np.testing.assert_allclose(full["close_adj"][:4], prefix["close_adj"])
        self.assertAlmostEqual(full["close_adj"][3], 2000.0)
        # cash dividend only
        div = causal_adjust(dates[:3], [2000, 2000, 2000], [2000] * 3, [2000] * 3,
                            [2000, 2000, 2000], [(20260102, 1.0, 0.5)])
        self.assertEqual(div["ref_raw"][1], 1950)
        self.assertAlmostEqual(div["close_adj"][1], 2000 * 2000 / 1950)
        # rights issue negative cash
        rights = causal_adjust([1, 2], [523, 523], [523, 523], [523, 523], [523, 523],
                               [(2, 1.4, -1.344)])
        self.assertEqual(rights["ref_raw"][1], 470)

    def test_future_financials_and_0430_collision_not_leaked(self):
        rows = [
            dict(known=20250430, report_date=20250331, avail_date=20250430,
                 f242=60000.0, f239=100.0, f264=50.0),
            dict(known=20250520, report_date=20241231, avail_date=20250430,
                 f242=90000.0, f239=100.0, f264=50.0),
            dict(known=20260430, report_date=20260331, avail_date=20260430,
                 f242=30000.0, f239=100.0, f264=50.0),
        ]
        dates = np.array([20250429, 20250430, 20250505, 20250520, 20250525, 20260429, 20260430])
        fin = pit_fin_arrays(dates, rows)
        self.assertEqual(fin["holders"][0], 0.0)       # not yet visible
        self.assertEqual(fin["holders"][1], 60000.0)   # Q1 visible on 0430
        self.assertEqual(fin["holders"][2], 60000.0)   # delayed annual known 0520 not visible
        self.assertEqual(fin["holders"][3], 60000.0)   # Q1 remains latest report_date
        self.assertEqual(fin["holders"][5], 60000.0)   # 2026 Q1 not visible until 0430
        self.assertEqual(fin["holders"][6], 30000.0)

    def test_share_capital_future_row_and_gpcw_are_isolated(self):
        con = sqlite3.connect(":memory:")
        con.executescript("""
            CREATE TABLE share_capital(symbol TEXT, date INTEGER, float_a_shares INTEGER,
                total_shares INTEGER, source TEXT);
            CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER, f314 REAL);
        """)
        con.executemany("INSERT INTO share_capital VALUES(?,?,?,?,?)", [
            ("a", 20260101, 50_000_000, 60_000_000, "gbbq"),
            ("a", 20260201, 70_000_000, 80_000_000, "gbbq"),
            ("a", 20251231, 90_000_000, 95_000_000, "gpcw"),
        ])
        con.execute("INSERT INTO financials VALUES('a',20251231,20260115,260114.0)")
        con.commit()
        before = load_latest_share_capital(con, 20260120, allow_gpcw=True)
        self.assertEqual(before["a"]["float_a_shares"], 50_000_000)
        at_feb = load_latest_share_capital(con, 20260215, allow_gpcw=True)
        self.assertEqual(at_feb["a"]["float_a_shares"], 70_000_000)
        con.close()
        # cap_arrays uses right-closed effective dates and ignores rows after bar date
        caps = [dict(date=20260101, float_a_shares=50.0), dict(date=20260201, float_a_shares=70.0)]
        arr = cap_arrays(np.array([20260101, 20260131, 20260201]), caps)
        np.testing.assert_allclose(arr, [50.0, 50.0, 70.0])

    def test_stock_loader_truncates_future_bars_and_out_of_range_events(self):
        con = sqlite3.connect(":memory:")
        con.executescript("""
            CREATE TABLE daily_prices(symbol TEXT, date INTEGER, open_raw INTEGER, high_raw INTEGER,
                low_raw INTEGER, close_raw INTEGER, amount_yuan REAL, volume_shares INTEGER);
            CREATE TABLE adjust_events(symbol TEXT, date INTEGER, source TEXT, seq INTEGER,
                m_factor REAL, c_amount REAL);
            CREATE TABLE share_capital(symbol TEXT, date INTEGER, float_a_shares INTEGER,
                total_shares INTEGER, source TEXT);
            CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER,
                f314 REAL, f242 REAL, f239 REAL, f264 REAL);
        """)
        for d, c in ((20260101, 2000), (20260102, 2000), (20260103, 1000), (20260104, 1100)):
            con.execute("INSERT INTO daily_prices VALUES('sh600001',?,?,?,?,?,1e8,1e6)",
                        (d, c, c, c, c))
        con.execute("INSERT INTO adjust_events VALUES('sh600001',20260103,'gbbq',0,2.0,0.0)")
        con.execute("INSERT INTO adjust_events VALUES('sh600001',20260105,'gbbq',0,1.0,50.0)")
        con.execute("INSERT INTO share_capital VALUES('sh600001',20260101,1e8,1e8,'gbbq')")
        con.execute("INSERT INTO financials VALUES('sh600001',20251231,20260430,260428,50000,1e8,5e7)")
        con.commit()
        meta = dict(symbol="sh600001", code="600001", name="测试", board="SH_MAIN",
                    active_status="active", is_st_current=False, is_main=True,
                    is_legacy_board=True, is_active=True)
        sd = load_stock_data(con, meta, start=20260101, end=20260103,
                             cap_series={"sh600001": [dict(date=20260101, float_a_shares=1e8)]},
                             fin_map={})
        self.assertEqual(sd.dates.tolist(), [20260101, 20260102, 20260103])
        self.assertAlmostEqual(sd.close_adj[-1], 20.0)
        con.close()


if __name__ == "__main__":
    unittest.main()
