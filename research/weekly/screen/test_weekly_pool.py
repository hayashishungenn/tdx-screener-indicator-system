
import sqlite3
import tempfile
import unittest
from pathlib import Path

import pandas as pd
import numpy as np

from weekly_labels import annotate_pool, require_week_end
from weekly_pool import (announcement_date, continuous, margin_snapshot,
                         visible_financials, weekly_rank)


class WeeklyPoolTests(unittest.TestCase):
    def test_incomplete_week_rejected_including_latest_wednesday(self):
        with sqlite3.connect(":memory:") as con:
            con.execute("CREATE TABLE trading_calendar(date INTEGER, is_trading INTEGER)")
            con.execute("INSERT INTO trading_calendar VALUES (20261216,1)")
            with self.assertRaisesRegex(ValueError, "Week not complete"):
                require_week_end(con, 20261216)
            con.execute("INSERT INTO trading_calendar VALUES (20261218,1)")
            with self.assertRaisesRegex(ValueError, "Week not complete"):
                require_week_end(con, 20261216)
            require_week_end(con, 20261218)

    def test_verified_short_week_and_conflict(self):
        with sqlite3.connect(":memory:") as con, tempfile.TemporaryDirectory() as tmp:
            con.execute("CREATE TABLE trading_calendar(date INTEGER, is_trading INTEGER)")
            con.execute("INSERT INTO trading_calendar VALUES (20261217,1)")
            calendar = Path(tmp) / "calendar.csv"
            calendar.write_text("date,is_trading\n2026-12-18,0\n", encoding="utf8")
            require_week_end(con, 20261217, calendar)
            con.execute("INSERT INTO trading_calendar VALUES (20261218,1)")
            with self.assertRaisesRegex(ValueError, "conflicts"):
                require_week_end(con, 20261217, calendar)

    def test_labels_preserve_fixed_fifty_and_ignore_future_rows(self):
        rows = pd.DataFrame(dict(
            symbol=[f"sh600{i:03}" for i in range(51)],
            tier=[0]*51, margin=[None]*51, float_yuan=list(range(51)),
            total=[80]*51, dist_high=[-30]*51,
        ))
        ranked = weekly_rank(rows)
        dates = pd.bdate_range(end="2026-12-11", periods=220).strftime("%Y%m%d").astype(int).tolist()
        p = pd.DataFrame(dict(symbol=ranked.symbol.iloc[0], date=dates,
                              c=[10+i/100 for i in range(len(dates))],
                              h=[11+i/100 for i in range(len(dates))],
                              l=[9+i/100 for i in range(len(dates))], volume_shares=100))
        expected = annotate_pool(ranked, p, dates, 20261211)
        future = p.iloc[[-1]].assign(date=20261214, c=999, h=999)
        actual = annotate_pool(ranked, pd.concat([p,future]), dates, 20261211)
        self.assertEqual(len(actual), 50)
        self.assertEqual(actual.weekly_label_date.iloc[0], 20261211)
        self.assertTrue(pd.isna(actual.weekly_label_date.iloc[1]))
        pd.testing.assert_frame_equal(actual, expected)
        pd.testing.assert_frame_equal(actual[ranked.columns], ranked)

    def test_too_few_is_not_padded(self):
        with self.assertRaisesRegex(ValueError, "Only 0"):
            weekly_rank(pd.DataFrame())

    def test_margin_snapshot_uses_latest_date_not_after_asof(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "margin.csv"
            path.write_text(
                "date,symbol\n2026-12-10,sh600000\n20261217,sz000001\n"
                "20261217,sh600000\n20261219,sz000002\n", encoding="utf-8-sig")
            day, symbols = margin_snapshot(path, 20261218)
            self.assertEqual(day, 20261217)
            self.assertEqual(symbols, {"sh600000", "sz000001"})
            day, symbols = margin_snapshot(path, 20261215)
            self.assertEqual((day, symbols), (20261210, {"sh600000"}))
            with self.assertRaisesRegex(ValueError, "No margin snapshot"):
                margin_snapshot(path, 20261209)

    def test_weekly_rank_priority_and_fixed_limit(self):
        rows = pd.DataFrame([dict(
            symbol=f"sh600{i:03d}", tier=0 if i < 50 else 1,
            margin=(i % 3 == 0), float_yuan=1000 - i, total=80, dist_high=-30,
        ) for i in range(60)])
        ranked = weekly_rank(rows)
        self.assertEqual(len(ranked), 50)
        self.assertEqual(ranked["rank"].tolist(), list(range(1, 51)))
        self.assertTrue((ranked.tier == 0).all())
        self.assertEqual(ranked.iloc[0].symbol, "sh600049")
        self.assertFalse(ranked.margin.iloc[:33].any())
        self.assertTrue(ranked.margin.iloc[33:].all())
        for _, group in ranked.groupby("margin"):
            self.assertTrue(group.float_yuan.is_monotonic_increasing)

    def test_announcement_date_and_legacy_visibility(self):
        got = announcement_date(pd.Series([251102.0, 0.0, 991231.0, 261113.0, None]))
        self.assertEqual(got.iloc[0], 20251102.0)
        self.assertEqual(got.iloc[3], 20261113.0)
        self.assertTrue(pd.isna(got.iloc[1]) and pd.isna(got.iloc[2]) and pd.isna(got.iloc[4]))
        fin = pd.DataFrame(dict(
            symbol=["a", "a", "b"], report_date=[20250930, 20260331, 20251231],
            avail_date=[20251031, 20260430, 20260430], f242=[80000, 50000, 60000],
            f314=[251102.0, 260528.0, 991231.0]))
        may1 = visible_financials(fin, 20260501, legacy=True)
        self.assertEqual(may1.set_index("symbol").f242.to_dict(), {"a": 80000, "b": 60000})
        may28 = visible_financials(fin, 20260528, legacy=True)
        self.assertEqual(may28[may28.symbol == "a"].f242.iloc[-1], 50000)

    def test_continuous_applies_ex_rights_factor(self):
        g = pd.DataFrame(dict(date=[20261217, 20261221, 20261222],
                              c_raw=[10.0, 5.0, 5.2], h_raw=[10.0, 5.1, 5.3]))
        c, h = continuous(g, [(20261221, 2.0, 0.0)])
        pd.testing.assert_series_equal(pd.Series(c), pd.Series([10.0, 10.0, 10.4]),
                                       check_exact=False, rtol=1e-12)
        pd.testing.assert_series_equal(pd.Series(h), pd.Series([10.0, 10.2, 10.6]),
                                       check_exact=False, rtol=1e-12)

    def test_continuous_same_day_events_follow_given_order(self):
        g = pd.DataFrame(dict(date=[20261217, 20261221, 20261222],
                              c_raw=[12.0, 6.0, 6.3], h_raw=[12.0, 6.1, 6.4]))
        seq0_first = continuous(g, [(20261221, 1.0, 0.5), (20261221, 1.2, 0.0)])
        seq1_first = continuous(g, [(20261221, 1.2, 0.0), (20261221, 1.0, 0.5)])
        expected_ref = (12.0 - 0.5) / 1.2
        scaled = 12.0 / expected_ref
        np.testing.assert_allclose(seq0_first[0], [12.0, 6.0 * scaled, 6.3 * scaled],
                                   rtol=1e-12)
        self.assertFalse(np.allclose(seq0_first[0], seq1_first[0]))


if __name__ == "__main__":
    unittest.main()
