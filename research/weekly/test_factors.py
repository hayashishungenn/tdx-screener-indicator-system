import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

FACTORS = Path(__file__).resolve().parent / "factors.py"


def weekdays(start, periods):
    return [int(d.strftime("%Y%m%d")) for d in pd.bdate_range(start, periods=periods)]


def market_rows(dates, ex_idx=262):
    n = len(dates)
    target = np.rint(2000 - 800 * np.arange(n) / (n - 1)).astype(int)
    base = []
    for i, day in enumerate(dates):
        c = int(target[i])
        o = int(target[i - 1]) if i else c
        if i and dates[i - 1] in fridays(dates):  # 周五信号日次一交易日（周一）开盘
            o = int(np.floor(target[i - 1] * 1.05 + 0.5))
        h = c + 10
        l = c - 10
        base.append((day, o, h, l, c))
    return target, base


def fridays(dates):
    return {dates[i] for i in range(len(dates)) if pd.Timestamp(str(dates[i])).weekday() == 4}


def build_db(path, dates, events_insertion):
    target, base = market_rows(dates)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE index_daily(symbol TEXT, date INTEGER, open_raw INTEGER, close_raw INTEGER)")
    con.executemany("INSERT INTO index_daily VALUES('sh000300',?,1000,1000)", [(d,) for d in dates])
    con.execute("CREATE TABLE stocks(symbol TEXT, board TEXT, name TEXT, active_status TEXT)")
    stocks = [
        ("sh600001", "SH_MAIN", "送转样本", "active"),
        ("sh600002", "SH_MAIN", "等价样本", "active"),
        ("sh600003", "SH_MAIN", "ST测试", "active"),
        ("sh600004", "SH_MAIN", "普通测试", "active"),
        ("sh600005", "SH_MAIN", "披露测试", "active"),
        ("sh600006", "SH_MAIN", "顺序甲", "active"),
        ("sh600007", "SH_MAIN", "顺序乙", "active"),
    ]
    con.executemany("INSERT INTO stocks VALUES(?,?,?,?)", stocks)
    con.execute("""CREATE TABLE daily_prices(symbol TEXT, date INTEGER, open_raw INTEGER,
        high_raw INTEGER, low_raw INTEGER, close_raw INTEGER, amount_yuan REAL, volume_shares INTEGER)""")
    con.execute("""CREATE TABLE adjust_events(symbol TEXT, date INTEGER, source TEXT,
        seq INTEGER, m_factor REAL, c_amount REAL)""")
    con.execute("CREATE TABLE share_capital(symbol TEXT, date INTEGER, float_a_shares INTEGER)")
    con.execute("""CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER,
        f242 REAL, f239 REAL, f264 REAL, f314 REAL)""")
    ex_idx = 262
    ex_day = dates[ex_idx]
    for sym, _, _, _ in stocks:
        for i, (day, o, h, l, c) in enumerate(base):
            if sym == "sh600001" and i < ex_idx:  # 10 送 10：除权日前原始价翻倍
                o, h, l, c = o * 2, h * 2, l * 2, c * 2
            con.execute("INSERT INTO daily_prices VALUES(?,?,?,?,?,?,?,?)",
                        (sym, day, o, h, l, c, 1e8, 1e8))
        con.execute("INSERT INTO share_capital VALUES(?,?,?)", (sym, 20170101, 100_000_000))
        con.execute("INSERT INTO financials VALUES(?,?,?,?,?,?,?)",
                    (sym, 20161231, 20170430, 50000, 1e8, 6e7, 20170428))
    con.execute("INSERT INTO financials VALUES(?,?,?,?,?,?,?)",
                ("sh600005", 20171231, dates[265], 80000, 1.2e8, 7e7, int(str(dates[275])[2:])))
    con.execute("INSERT INTO adjust_events VALUES('sh600001',?,'test',0,2.0,0.0)", (ex_day,))
    for sym in ("sh600006", "sh600007"):
        seq_order = [(0, 1.0, 0.5), (1, 1.05, 0.0)]
        if sym == "sh600007":
            seq_order = list(reversed(seq_order))
        for seq, factor, cash in seq_order:
            con.execute("INSERT INTO adjust_events VALUES(?,?,'test',?,?,?)",
                        (sym, ex_day, seq, factor, cash))
    con.commit()
    con.close()
    return target, base


def run_factors(db_path, workdir):
    Path(workdir).mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, str(FACTORS), str(db_path)], cwd=workdir, check=True,
                   capture_output=True, text=True)
    return pd.read_csv(Path(workdir) / "features.csv.gz")


class FactorsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.dates = weekdays("2018-01-01", 320)
        db1 = root / "one.db"
        cls.build_meta = build_db(db1, cls.dates, None)
        cls.feat1 = run_factors(db1, root / "work1")
        db2 = root / "two.db"
        build_db(db2, cls.dates, None)
        # 第二个库把 sh600007 的同日事件改为按 seq 逆序插入，检验查询是否按 date,seq 稳定读取。
        con = sqlite3.connect(db2)
        con.execute("DELETE FROM adjust_events WHERE symbol='sh600007'")
        con.execute("INSERT INTO adjust_events VALUES('sh600007',?,'test',1,1.05,0.0)", (cls.dates[262],))
        con.execute("INSERT INTO adjust_events VALUES('sh600007',?,'test',0,1.0,0.5)", (cls.dates[262],))
        con.commit()
        con.close()
        cls.feat2 = run_factors(db2, root / "work2")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_ex_rights_gap_technical_features_equal_to_no_gap(self):
        a = self.feat1[(self.feat1.symbol == "sh600001") & (self.feat1.date > self.dates[262])].sort_values("date").reset_index(drop=True)
        b = self.feat1[(self.feat1.symbol == "sh600002") & (self.feat1.date > self.dates[262])].sort_values("date").reset_index(drop=True)
        self.assertGreater(len(a), 5)
        self.assertEqual(a.date.tolist(), b.date.tolist())
        self.assertEqual(a.entry.tolist(), b.entry.tolist())
        for col in ("st", "pb", "duck", "tech", "score", "rsi", "dev", "bavg", "dist", "r",
                    "vr", "bot", "gp", "prefer", "lift", "turn"):
            np.testing.assert_allclose(a[col].to_numpy(float), b[col].to_numpy(float),
                                       rtol=1e-9, atol=1e-9, err_msg=col)
        np.testing.assert_allclose(a.price, b.price)
        np.testing.assert_allclose(a.mv, b.mv)

    def test_st_limit_blocks_five_percent_open_entry(self):
        st = self.feat1[self.feat1.symbol == "sh600003"].sort_values("date")
        normal = self.feat1[self.feat1.symbol == "sh600004"].sort_values("date")
        self.assertGreater(len(st), 5)
        self.assertTrue((st.entry == 0).all())
        before_last = normal[normal.date < self.dates[-1]]
        self.assertTrue((before_last.entry > 0).all())

    def test_announcement_date_controls_financial_visibility(self):
        e = self.feat1[self.feat1.symbol == "sh600005"].set_index("date")
        self.assertEqual(int(e.loc[self.dates[269], "gd"]), 50000)
        self.assertEqual(int(e.loc[self.dates[274], "gd"]), 50000)
        self.assertEqual(int(e.loc[self.dates[279], "gd"]), 80000)

    def test_same_day_events_follow_seq_not_insertion_order(self):
        a = self.feat1[self.feat1.symbol == "sh600006"].sort_values("date").reset_index(drop=True)
        b = self.feat2[self.feat2.symbol == "sh600007"].sort_values("date").reset_index(drop=True)
        self.assertGreater(len(a), 5)
        self.assertEqual(a.date.tolist(), b.date.tolist())
        for col in ("st", "pb", "duck", "tech", "score", "rsi", "dev", "bavg", "dist", "r"):
            np.testing.assert_allclose(a[col].to_numpy(float), b[col].to_numpy(float),
                                       rtol=1e-9, atol=1e-9, err_msg=col)


if __name__ == "__main__":
    unittest.main()
