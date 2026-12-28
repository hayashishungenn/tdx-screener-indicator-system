
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import numpy as np

_WEEKLY_DIR = Path(__file__).resolve().parents[1]
if str(_WEEKLY_DIR) not in sys.path:
    sys.path.insert(0, str(_WEEKLY_DIR))

from adjustment import apply_ex_rights
from market_calendar import load_trading_days
from weekly_labels import annotate_pool, require_week_end
from weekly_pool import (announcement_date, continuous, margin_snapshot,
                         scan, visible_financials, weekly_rank)


def _weekdays_ending(end, count):
    days = []
    cur = date(int(str(end)[:4]), int(str(end)[4:6]), int(str(end)[6:8]))
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(int(cur.strftime("%Y%m%d")))
        cur -= timedelta(days=1)
    return sorted(days)


def make_weekly_scan_db(asof, ex_date=None, future_event=False):
    days = _weekdays_ending(asof, 320)
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE trading_calendar(date INTEGER PRIMARY KEY, is_trading INTEGER);
        CREATE TABLE daily_prices(symbol TEXT, date INTEGER, open_raw INTEGER, high_raw INTEGER,
            low_raw INTEGER, close_raw INTEGER, open_qfq INTEGER, high_qfq INTEGER,
            low_qfq INTEGER, close_qfq INTEGER, amount_yuan REAL, volume_shares INTEGER);
        CREATE TABLE stocks(symbol TEXT, code TEXT, name TEXT, board TEXT, active_status TEXT);
        CREATE TABLE share_capital(symbol TEXT, date INTEGER, float_a_shares INTEGER, total_shares INTEGER);
        CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER, f242 REAL, f314 REAL);
        CREATE TABLE adjust_events(symbol TEXT, date INTEGER, source TEXT, seq INTEGER,
            m_factor REAL, c_amount REAL);
    """)
    con.executemany("INSERT INTO trading_calendar VALUES(?,1)", [(d,) for d in days])
    symbols = [f"sh600{i:03d}" for i in range(50)]
    ex_idx = days.index(ex_date) if ex_date is not None else None
    for sym in symbols:
        con.execute("INSERT INTO stocks VALUES(?,?,?,?,?)", (sym, sym[2:], "测试", "SH_MAIN", "active"))
        con.execute("INSERT INTO share_capital VALUES(?,?,?,?)", (sym, 20260101, 100_000_000, 100_000_000))
        con.execute("INSERT INTO financials VALUES(?,?,?,?,?)",
                    (sym, 20251231, 20260430, 50000, 260428.0))
        for i, d in enumerate(days):
            is_target_ex = (sym == "sh600000" and ex_date is not None and d == ex_date)
            raw = 1050 if is_target_ex else 2000
            if sym == "sh600000" and ex_idx is not None:
                if i == ex_idx - 3:
                    raw = 2300
                elif i == ex_idx - 2:
                    raw = 2200
                elif i == ex_idx - 1:
                    raw = 2000
            qfq = raw // 2  # affine-style distorted pre-adjusted column, must be ignored
            amount = 200_000_000 if is_target_ex else 100_000_000
            volume = 2_000_000 if is_target_ex else 1_000_000
            con.execute("INSERT INTO daily_prices VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (sym, d, raw, raw, raw, raw, qfq, qfq, qfq, qfq, amount, volume))
    if ex_date is not None:
        con.execute("INSERT INTO adjust_events VALUES('sh600000',?,'test',0,2.0,0.0)", (ex_date,))
    if future_event:
        con.execute("INSERT INTO adjust_events VALUES('sh600000',20261228,'test',0,2.0,50.0)")
    con.commit()
    return con, symbols


def _scan_weekly(con, asof, tmp):
    margin = Path(tmp) / "margin.csv"
    lines = ["date,symbol"] + [f"{asof},sh600{i:03d}" for i in range(50)]
    margin.write_text("\n".join(lines) + "\n", encoding="utf-8")
    args = SimpleNamespace(mode="weekly", board="main", asof=asof, margin=margin,
                           calendar=None, limit=50, cap=300, holders=120000)
    return scan(con, args)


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
        # Reference price is rounded half-up to cents after each event (T1).
        expected_ref = 9.58
        scaled = 12.0 / expected_ref
        np.testing.assert_allclose(seq0_first[0], [12.0, 6.0 * scaled, 6.3 * scaled],
                                   rtol=1e-12)
        self.assertFalse(np.allclose(seq0_first[0], seq1_first[0]))

    def test_ex_rights_rounding_and_1999_announcement(self):
        self.assertEqual(apply_ex_rights(2711, 1.42, 0.0), 1909)
        got = announcement_date(pd.Series([990428.0, 991231.0, 0.0, None]))
        self.assertEqual(got.iloc[0], 19990428.0)
        self.assertTrue(got.iloc[1:].isna().all())

    def test_visible_financials_filters_future_known_before_tail(self):
        fin = pd.DataFrame(dict(
            symbol=["a"] * 4,
            report_date=[20250630, 20250930, 20251231, 20260331],
            avail_date=[20250831, 20251031, 20260430, 20260430],
            f242=[90, 80, 70, 60],
            f314=[250830.0, 251102.0, 260428.0, 260630.0],
        ))
        visible = visible_financials(fin, 20260601, legacy=False)
        self.assertEqual(visible.report_date.tolist(), [20250630, 20250930, 20251231])
        self.assertEqual(visible.tail(3).f242.iloc[-1], 70)
        legacy_visible = visible_financials(fin, 20260601, legacy=True)
        self.assertEqual(legacy_visible.report_date.tolist(), [20250630, 20250930, 20251231])

    def test_known_market_closure_is_excluded_with_warning(self):
        with sqlite3.connect(":memory:") as con:
            con.execute("CREATE TABLE trading_calendar(date INTEGER, is_trading INTEGER)")
            con.executemany("INSERT INTO trading_calendar VALUES(?,?)",
                            [(20181228, 1), (20181231, 1), (20190102, 1)])
            with self.assertWarns(RuntimeWarning):
                days = load_trading_days(con, end=20190102, context="test")
            self.assertEqual(days, [20181228, 20190102])

    def test_weekly_asof_before_split_uses_causal_adjustment(self):
        asof = 20261225
        with tempfile.TemporaryDirectory() as tmp1, tempfile.TemporaryDirectory() as tmp2:
            con_plain, _ = make_weekly_scan_db(asof, future_event=False)
            con_future, _ = make_weekly_scan_db(asof, future_event=True)
            try:
                plain = _scan_weekly(con_plain, asof, tmp1)
                future = _scan_weekly(con_future, asof, tmp2)
            finally:
                con_plain.close(); con_future.close()
        self.assertEqual(len(plain), 50)
        pd.testing.assert_frame_equal(plain, future)
        target = plain.set_index("symbol").loc["sh600000"]
        self.assertAlmostEqual(float(target.dist_ma20), 0.0, places=1)
        self.assertAlmostEqual(float(target.price), 20.0, places=2)

    def test_weekly_ex_rights_day_five_percent_volume_is_not_stale(self):
        asof = 20261225
        with tempfile.TemporaryDirectory() as tmp:
            con, _ = make_weekly_scan_db(asof, ex_date=asof)
            try:
                selected = _scan_weekly(con, asof, tmp)
            finally:
                con.close()
        self.assertEqual(len(selected), 50)
        target = selected.set_index("symbol").loc["sh600000"]
        self.assertAlmostEqual(float(target.day_pct), 5.0, places=1)
        self.assertFalse(bool(target.stale))


if __name__ == "__main__":
    unittest.main()
