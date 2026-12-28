"""R1-FIX-4 regression tests for causal financial ordering in factors.py."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_WEEKLY_DIR = Path(__file__).resolve().parent
if str(_WEEKLY_DIR) not in sys.path:
    sys.path.insert(0, str(_WEEKLY_DIR))

import factors


class R1FactorsPitTests(unittest.TestCase):
    def test_delayed_annual_does_not_override_newer_quarter(self):
        rows = [
            dict(known=20250430, report_date=20250331, avail_date=20250430,
                 f242=60000.0, f239=1.0, f264=1.0),
            dict(known=20250520, report_date=20241231, avail_date=20250430,
                 f242=90000.0, f239=1.0, f264=1.0),
            dict(known=20250430, report_date=20241231, avail_date=20250430,
                 f242=90000.0, f239=1.0, f264=1.0),
        ]
        gd, g1, g2, *_ = factors._pit_top3(rows, [20250525])
        self.assertEqual(gd[0], 60000.0)
        self.assertEqual(g1[0], 90000.0)
        self.assertEqual(g2[0], 0.0)
        mom = gd[0] / g1[0] - 1.0
        self.assertLess(mom, 0.0)  # -33.3%, not the old inverted +50%

    def test_import_has_no_database_or_csv_side_effect(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ)
            env["PYTHONPATH"] = str(_WEEKLY_DIR)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            subprocess.run([sys.executable, "-B", "-c", "import factors"],
                           cwd=tmp, env=env, check=True, capture_output=True, text=True)
            self.assertFalse((Path(tmp) / "calendar.csv").exists())
            self.assertFalse((Path(tmp) / "features.csv.gz").exists())


if __name__ == "__main__":
    unittest.main()
