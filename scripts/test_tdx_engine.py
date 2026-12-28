import math
import unittest

import numpy as np

from tdx_engine import (build_func_table, eval_formula_and_get_signal, fn_barslast, fn_count,
                        fn_ema, fn_filter, fn_hhv, fn_llv, fn_ma, fn_ref, fn_round2,
                        fn_sma, fn_std, fn_wma)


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

    def test_variable_ref_and_count_are_causal_per_bar(self):
        close = np.arange(10.0, 101.0, 10.0)[:, None]
        condition = np.array([0, 1, 0, 0, 0, 0, 0, 0, 0, 0], dtype=float)[:, None]
        ago = fn_barslast(condition)
        self.assertTrue(np.isnan(ago[0, 0]))
        ref = fn_ref(close, ago)
        np.testing.assert_allclose(ref[1:, 0], np.full(9, 20.0))
        self.assertTrue(np.isnan(ref[0, 0]))
        values = np.array([[0, 1], [1, 1], [0, 1], [1, 0]], dtype=float)
        lengths = np.array([[np.nan, 0], [1, 1], [2, 2], [0, 3]], dtype=float)
        np.testing.assert_array_equal(fn_count(values, lengths), [[0, 1], [1, 1], [1, 2], [2, 2]])

    def test_static_window_functions_reject_variable_window(self):
        close = np.arange(1.0, 61.0)[:, None]
        base, funcs = setup((60, 1), close)
        mask = np.ones((60, 1), dtype=bool)
        for func, body in (("MA", "MA(C,A)"), ("HHV", "HHV(C,A)"), ("LLV", "LLV(C,A)"),
                           ("STD", "STD(C,A)"), ("EMA", "EMA(C,A)"), ("SMA", "SMA(C,A,1)")):
            with self.subTest(func=func):
                sig, status = eval_formula_and_get_signal(
                    f"A:=BARSLAST(C=20); XG:{body}>0;", base, funcs, (60, 1), mask)
                self.assertIsNone(sig)
                self.assertEqual(status, f"不支持变量窗口:{func}")

    def test_suspension_nan_is_treated_as_missing_bar(self):
        close = np.arange(100.0, 140.0)[:, None]
        close[25, 0] = np.nan
        ma20 = fn_ma(close, 20)
        self.assertTrue(np.isnan(ma20[25, 0]))
        self.assertTrue(np.isfinite(ma20[26, 0]))
        expected = np.mean(np.r_[close[6:25, 0], close[26, 0]])
        self.assertAlmostEqual(ma20[26, 0], expected)
        self.assertEqual(fn_ref(close, 1)[26, 0], close[24, 0])
        for values in (fn_ema(close, 20), fn_sma(close, 20, 1), fn_hhv(close, 20), fn_llv(close, 20)):
            self.assertTrue(np.isnan(values[25, 0]))
            self.assertTrue(np.isfinite(values[26, 0]))
        cond = np.zeros((40, 1), dtype=float)
        cond[24, 0] = 1.0
        cond[25, 0] = np.nan
        cond[30, 0] = 1.0
        cond[31, 0] = 1.0
        filtered = fn_filter(cond, 5)[:, 0]
        self.assertEqual(filtered[24], 1.0)
        self.assertTrue(np.isnan(filtered[25]))
        self.assertEqual(filtered[30], 0.0)
        self.assertEqual(filtered[31], 1.0)

    def test_std_centered_variance_large_offset(self):
        pattern = np.array([0.0, 1.0, 0.0, 1.0, 0.0, 1.0, 0.0, 1.0])
        x = (1e9 + pattern)[:, None]
        expected = float(np.std(pattern, ddof=1))
        self.assertAlmostEqual(fn_std(x, 8)[-1, 0], expected, places=9)
        _, funcs = setup((8, 1), x)
        self.assertAlmostEqual(funcs["STD"](x, 8)[-1, 0], expected, places=9)
        self.assertEqual(fn_std(x, 8)[-1, 0], 0.5345224838248488)

    def test_namelike_prefix_and_nameinclude_substring(self):
        funcs = build_func_table((4, 2), ["600001", "600002"], ["ST测试", "测试ST"],
                                 np.ones((4, 2)))
        np.testing.assert_array_equal(funcs["NAMELIKE"]("ST")[0, :], [1.0, 0.0])
        np.testing.assert_array_equal(funcs["NAMEINCLUDE"]("ST")[0, :], [1.0, 1.0])

    def test_tiny_nonzero_division_is_not_nan(self):
        close = np.arange(1.0, 61.0)[:, None]
        base, funcs = setup((60, 1), close)
        mask = np.ones((60, 1), dtype=bool)
        sig, status = eval_formula_and_get_signal(
            "XG:1/0.000000000001>0;", base, funcs, (60, 1), mask)
        self.assertEqual(status, "OK")
        self.assertTrue(sig[1].all())


class FormulaRejectionTests(unittest.TestCase):
    def test_const_rejected_in_logic_but_allowed_in_drawing(self):
        close = np.arange(1.0, 61.0)[:, None]
        base, funcs = setup((60, 1), close)
        mask = np.ones((60, 1), dtype=bool)
        for code in ("A:=CONST(C); XG:C<A;", "XG:C<CONST(C);", "DRAW_A:=CONST(C); XG:C>0;"):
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

    def test_future_snapshot_refs_are_intercepted_with_pit_opt_in(self):
        close = np.arange(1.0, 61.0)[:, None]
        base, funcs = setup((60, 1), close)
        mask = np.ones((60, 1), dtype=bool)
        for code, name in (("XG:ISLASTBAR;", "ISLASTBAR"),
                           ("XG:CURRBARSCOUNT>0;", "CURRBARSCOUNT"),
                           ("XG:TOTALBARSCOUNT>0;", "TOTALBARSCOUNT"),
                           ("XG:CAPITAL>0;", "CAPITAL"),
                           ("XG:FINONE(242,0,0)>0;", "FINONE")):
            with self.subTest(name=name):
                sig, status = eval_formula_and_get_signal(code, base, funcs, (60, 1), mask)
                self.assertIsNone(sig)
                self.assertIn("静态快照引用", status)
                self.assertIn(name, status)
        pit_base = {**base, "CAPITAL": np.ones((60, 1))}
        sig, status = eval_formula_and_get_signal(
            "XG:CAPITAL>0;", pit_base, funcs, (60, 1), mask, pit_fields=("CAPITAL",))
        self.assertEqual(status, "OK")
        self.assertTrue(sig[1].all())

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
