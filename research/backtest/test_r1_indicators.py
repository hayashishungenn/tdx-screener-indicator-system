"""Tests for the six-indicator verification matrix."""
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_HERE = Path(__file__).resolve().parent
for _p in (_ROOT, _HERE, _ROOT / "research", _ROOT / "research" / "weekly"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from research.backtest.indicators import run_indicator_audit


class IndicatorMatrixTests(unittest.TestCase):
    def test_six_indicators_matrix_and_causal_prefix(self):
        result = run_indicator_audit(None)
        self.assertEqual(len(result["indicators"]), 6)
        self.assertIn("未验收", result["tdx_client_compile"])
        by_key = {x["key"]: x for x in result["indicators"]}
        for key, item in by_key.items():
            with self.subTest(key=key):
                self.assertTrue(item["prefix_invariant"], key)
                self.assertIn("未验收", item["tdx_client_compile"])
                self.assertEqual(item["file"].count(".txt"), 1)
        self.assertTrue(by_key["I01"]["pt_ok_tqflag_conflict_test"]["mutual_exclusion_confirmed"])
        self.assertTrue(by_key["I04"]["static_snapshot_intercept_confirmed"])
        for key in ("I02", "I05", "I06"):
            self.assertTrue(by_key[key]["false_positive_filter_confirmed"], key)
            default_sig = by_key[key]["engine_default"]["signal"]
            self.assertNotIn(default_sig, by_key[key]["forbidden_default"])


if __name__ == "__main__":
    unittest.main()
