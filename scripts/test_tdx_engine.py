import math
import unittest

import numpy as np

from tdx_engine import (build_func_table, eval_formula_and_get_signal, fn_hhv, fn_llv,
                        fn_round2, fn_std, fn_wma)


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


class FunctionSemanticsTests(unittest.TestCase):
    def test_hhv_llv_zero_and_extreme_values(self):
        x = np.array([[1.0], [3.0], [2.0], [4.0]])
        np.testing.assert_allclose(fn_hhv(x, 0)[:, 0], [1.0, 3.0, 3.0, 4.0])
        np.testing.assert_allclose(fn_llv(x, 0)[:, 0], [1.0, 1.0, 1.0, 1.0])
        np.testing.assert_allclose(fn_hhv(x, 2)[:, 0], [1.0, 3.0, 3.0, 4.0])
        leading = np.array([[np.nan], [2.0], [1.0], [5.0]])
        np.testing.assert_allclose(fn_hhv(leading, 0)[:, 0], [np.nan, 2.0, 2.0, 5.0], equal_nan=True)
        np.testing.assert_allclose(fn_llv(leading, 0)[:, 0], [np.nan, 2.0, 1.0, 1.0], equal_nan=True)
        empty = np.full((4, 1), np.nan)
        self.assertTrue(np.isnan(fn_hhv(empty, 0)).all())
        self.assertTrue(np.isnan(fn_llv(empty, 0)).all())
        tiny = np.array([[-1e30], [-2e30]])
        np.testing.assert_allclose(fn_hhv(tiny, 0)[:, 0], [-1e30, -1e30])
        huge = np.array([[1e30], [2e30]])
        np.testing.assert_allclose(fn_llv(huge, 0)[:, 0], [1e30, 1e30])

    def test_std_is_sample_and_stdp_is_population(self):
        values = np.array([[2.0], [4.0], [4.0], [4.0], [5.0], [5.0], [7.0], [9.0]])
        _, funcs = setup((8, 1), values)
        std = funcs["STD"](values, 8)[-1, 0]
        stdp = funcs["STDP"](values, 8)[-1, 0]
        self.assertAlmostEqual(stdp, 2.0)
        self.assertAlmostEqual(std, math.sqrt(32 / 7))
        self.assertAlmostEqual(fn_std(values, 8, ddof=0)[-1, 0], 2.0)
        self.assertAlmostEqual(fn_std(values, 8, ddof=1)[-1, 0], math.sqrt(32 / 7))

    def test_wma_weights_and_parameter_clamping(self):
        x = np.array([[1.0], [2.0], [3.0], [4.0]])
        y = fn_wma(x, 3)
        self.assertTrue(np.isnan(y[:2]).all())
        np.testing.assert_allclose(y[2:, 0], [14.0 / 6.0, 20.0 / 6.0])
        np.testing.assert_allclose(fn_wma(x, np.nan), x)
        self.assertTrue(np.isnan(fn_wma(x, 10000)).all())
        np.testing.assert_allclose(fn_wma(x, np.full((4, 1), 3.0)), y, equal_nan=True)

    def test_round2_accepts_array_digits(self):
        x = np.array([[1.2345], [2.3456], [-1.2355], [np.nan]])
        scalar = fn_round2(x, 2, x.shape)
        array_d = fn_round2(x, np.full(x.shape, 2.0), x.shape)
        np.testing.assert_allclose(array_d, scalar, equal_nan=True)
        mixed = fn_round2(x, np.array([[0.0], [1.0], [2.0], [3.0]]), x.shape)
        expected = [np.round(x[i, 0], i) for i in range(4)]
        np.testing.assert_allclose(mixed[:, 0], expected, equal_nan=True)


class FormulaRejectionTests(unittest.TestCase):
    def test_const_rejected_in_logic_but_allowed_in_drawing(self):
        close = np.arange(1.0, 61.0)[:, None]
        base, funcs = setup((60, 1), close)
        mask = np.ones((60, 1), dtype=bool)
        for code in ("A:=CONST(C); XG:C<A;", "XG:C<CONST(C);"):
            sig, status = eval_formula_and_get_signal(code, base, funcs, (60, 1), mask)
            self.assertIsNone(sig)
            self.assertIn("含未来函数:CONST", status)
        sig, status = eval_formula_and_get_signal(
            "DRAWTEXT_FIX(CONST(C),0,0,0,'备注'); XG:C>0;", base, funcs, (60, 1), mask)
        self.assertEqual(status, "OK")
        self.assertEqual(sig[0], "XG")
        self.assertTrue(sig[1].all())

    def test_tfilter_and_sumbars_are_explicitly_unsupported(self):
        close = np.arange(1.0, 61.0)[:, None]
        base, funcs = setup((60, 1), close)
        mask = np.ones((60, 1), dtype=bool)
        self.assertNotIn("TFILTER", funcs)
        self.assertNotIn("SUMBARS", funcs)
        self.assertNotIn("CONST", funcs)
        for code, name in (("XG:TFILTER(C>O,C<O,1);", "TFILTER"),
                           ("XG:SUMBARS(V,100)>0;", "SUMBARS")):
            sig, status = eval_formula_and_get_signal(code, base, funcs, (60, 1), mask)
            self.assertIsNone(sig)
            self.assertEqual(status, f"不支持函数:{name}")

    def test_continuous_values_beyond_first_50000_are_not_boolean_candidates(self):
        shape = (600, 100)
        close = np.zeros(shape)
        close[500:] = 1.0
        base, funcs = setup(shape, close)
        mask = np.ones(shape, dtype=bool)
        sig, status = eval_formula_and_get_signal("X:IF(C>0,2.5,0);", base, funcs, shape, mask)
        self.assertIsNone(sig)
        self.assertNotEqual(status, "OK")
        sig, status = eval_formula_and_get_signal("XG:C>0.5;", base, funcs, shape, mask)
        self.assertEqual(status, "OK")
        self.assertEqual(sig[0], "XG")
        self.assertEqual(int(sig[1].sum()), 10000)


if __name__ == "__main__":
    unittest.main()
