
import sqlite3
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from weekly_labels import annotate_pool, require_week_end
from weekly_pool import weekly_rank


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


if __name__ == "__main__":
    unittest.main()
