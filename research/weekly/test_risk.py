import contextlib
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

from pit import parse_f314_date
from risk_filter import flag, main


class RiskFilterTest(unittest.TestCase):
    def test_f314_century_and_sentinels(self):
        self.assertEqual(parse_f314_date(990428), 19990428)
        self.assertEqual(parse_f314_date(911231), 19911231)
        self.assertIsNone(parse_f314_date(991231))
        self.assertIsNone(parse_f314_date(0))
        self.assertIsNone(parse_f314_date(None))

    def test_avail_date_collision_prefers_disclosed_annual_report(self):
        fin = pd.DataFrame([
            ["a", 20231231, 20240430, 240320, 90, 9, 1],
            ["a", 20240331, 20240430, 240415, 100, 10, 1],
            ["a", 20241231, 20250430, 250320, 100, 10, 1],
            ["a", 20250331, 20250430, 250515, 120, 12, 2],
        ], columns="symbol report_date avail_date f314 f074 f096 f107".split())
        events = pd.DataFrame({"date": [20250505, 20250516], "symbol": ["a", "a"]})
        result = flag(events, fin)
        self.assertEqual(result.report_date.tolist(), [20241231, 20250331])
        self.assertEqual(result.valid.tolist(), [True, True])
        self.assertEqual(result.risk.tolist(), [0, 0])

    def test_flag(self):
        fin = pd.DataFrame([
            ['a', 20240930, 20241031, 241025, 100, 10, 1],
            ['a', 20250930, 20251031, 251102, 89, 6, 2]],
            columns='symbol report_date avail_date f314 f074 f096 f107'.split())
        ev = pd.DataFrame({'date': [20251031, 20251101, 20251102, 20251103],
                           'symbol': ['a'] * 4})
        r = flag(ev, fin)
        self.assertEqual(r.risk.tolist(), [0, 0, 0, 1])
        self.assertEqual(r.valid.tolist(), [False, False, False, True])
        self.assertTrue(r.sales.iloc[-1] and r.profit.iloc[-1] and not r.cash.iloc[-1])

    def test_main_with_synthetic_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = sqlite3.connect(root / "t.db")
            db.execute("CREATE TABLE financials(symbol,report_date,avail_date,f314,f074,f096,f107)")
            db.executemany("INSERT INTO financials VALUES(?,?,?,?,?,?,?)", [
                ('a', 20240930, 20241031, 241025, 100, 10, 1),
                ('a', 20250930, 20251031, 251102, 89, 6, 2)])
            db.commit()
            db.close()
            pd.DataFrame({'date': [20251031, 20251101, 20251102, 20251103],
                          'symbol': ['a'] * 4}).to_csv(root / "events.csv", index=False)
            pd.DataFrame({'date': [20251031, 20251101, 20251102, 20251103],
                          'symbol': ['a'] * 4, 'r5': [0.01, -0.02, 0.03, -0.04],
                          'r20': [0.02, -0.12, 0.05, -0.15],
                          'exit5': [20251201] * 4, 'exit20': [20251201] * 4}
                         ).to_csv(root / "features.csv.gz", index=False, compression="gzip")
            argv = ["risk_filter.py", "--db", str(root / "t.db"),
                    "--events", str(root / "events.csv"),
                    "--features", str(root / "features.csv.gz")]
            old = os.getcwd()
            try:
                os.chdir(root)
                with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
                    main()
            finally:
                os.chdir(old)
            self.assertEqual(len(pd.read_csv(root / "risk.csv")), 4)
            self.assertEqual(len(pd.read_csv(root / "audit.csv.gz")), 4)
            summary = pd.read_csv(root / "summary.csv")
            self.assertEqual(len(summary), 27)
            self.assertIn("同周收益差", summary.columns)


if __name__ == '__main__':
    unittest.main()
