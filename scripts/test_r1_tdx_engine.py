"""R1-FIX-2 regression tests for tdx_engine suspension and signal extraction."""
import unittest

import numpy as np

from tdx_engine import (CLASSIC_FUTURE_FUNCTIONS, build_func_table,
                        eval_formula_and_get_signal, fn_dma, fn_valuewhen)


def setup(shape, close):
    T, S = shape
    base = {
        "C": close, "CLOSE": close, "O": close, "OPEN": close,
        "H": close, "HIGH": close, "L": close, "LOW": close,
        "V": np.ones(shape), "VOL": np.ones(shape), "AMOUNT": np.ones(shape),
    }
    funcs = build_func_table(shape, ["600001"] * S, ["测试"] * S,
                             np.arange(1, T + 1)[:, None].repeat(S, axis=1))
    return base, funcs


class R1TdxFixTests(unittest.TestCase):
    def test_valuewhen_suspension_preserves_anchor(self):
        cond = np.array([[0], [1], [0], [np.nan], [0]], dtype=float)
        val = np.array([[10], [20], [30], [np.nan], [50]], dtype=float)
        got = fn_valuewhen(cond, val)[:, 0]
        np.testing.assert_allclose(got, [np.nan, 20.0, 20.0, np.nan, 20.0], equal_nan=True)

    def test_dma_suspension_outputs_nan_and_resumes(self):
        x = np.array([[10.0], [20.0], [np.nan], [30.0]])
        got = fn_dma(x, 0.5)[:, 0]
        np.testing.assert_allclose(got, [10.0, 15.0, np.nan, 22.5], equal_nan=True)

    def test_classic_future_functions_are_explicitly_classified(self):
        close = np.arange(1.0, 61.0)[:, None]
        base, funcs = setup((60, 1), close)
        mask = np.ones((60, 1), dtype=bool)
        self.assertEqual(set(CLASSIC_FUTURE_FUNCTIONS),
                         {"REFX", "BARSNEXT", "BACKSET", "ZIG", "PEAK", "TROUGH", "XMA"})
        samples = {
            "REFX": "XG:REFX(C,1)>0;",
            "BARSNEXT": "XG:BARSNEXT(C>0);",
            "BACKSET": "XG:BACKSET(C>0,3)>0;",
            "ZIG": "XG:ZIG(3,5)>0;",
            "PEAK": "XG:PEAK(C,3,1)>0;",
            "TROUGH": "XG:TROUGH(C,3,1)>0;",
            "XMA": "XG:XMA(C,5)>0;",
        }
        for name, code in samples.items():
            with self.subTest(name=name):
                sig, status = eval_formula_and_get_signal(code, base, funcs, (60, 1), mask)
                self.assertIsNone(sig)
                self.assertEqual(status, f"含未来函数:{name}")

    def test_target_signal_can_explicitly_select_sell_named_series(self):
        close = np.array([[10.0 + i % 3 for i in range(60)]]).T
        base, funcs = setup((60, 1), close)
        mask = np.ones((60, 1), dtype=bool)
        code = "BRK_CONF:=C<REF(C,1); XG:C>REF(C,1);"
        sig, status = eval_formula_and_get_signal(code, base, funcs, (60, 1), mask)
        self.assertEqual(status, "OK")
        self.assertEqual(sig[0], "XG")
        sig2, status2 = eval_formula_and_get_signal(
            code, base, funcs, (60, 1), mask, target_signal="BRK_CONF")
        self.assertEqual(status2, "OK")
        self.assertEqual(sig2[0], "BRK_CONF")
        self.assertTrue(sig2[1][close[:, 0] < np.r_[close[0, 0], close[:-1, 0]]].all())

    def test_high_position_intermediate_is_not_default_buy_candidate(self):
        close = np.arange(1.0, 61.0)[:, None]
        base, funcs = setup((60, 1), close)
        mask = np.ones((60, 1), dtype=bool)
        code = "IS_H40:=C>=HHV(C,40)*0.98;"
        sig, status = eval_formula_and_get_signal(code, base, funcs, (60, 1), mask)
        self.assertIsNone(sig)
        self.assertNotEqual(status, "OK")
        sig2, status2 = eval_formula_and_get_signal(
            code, base, funcs, (60, 1), mask, target_signal="IS_H40")
        self.assertEqual(status2, "OK")
        self.assertEqual(sig2[0], "IS_H40")


if __name__ == "__main__":
    unittest.main()
