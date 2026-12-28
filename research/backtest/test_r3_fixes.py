"""R3 regression suite: R3-FIX-1..10 and CE-R2-01..CE-R2-10 coverage."""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

_ROOT = Path(__file__).resolve().parents[2]
_HERE = Path(__file__).resolve().parent
for _p in (_ROOT, _HERE, _ROOT / "research", _ROOT / "research" / "weekly"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
for _p in (_ROOT / "research" / "weekly" / "screen" / "mainboard", _ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from research.backtest.config import DEFAULT_CONFIG, load_config
from research.backtest.data import (StockData, cap_arrays, coverage_stats, limit_pct_array,
                     load_financials, load_stock_meta)
from research.backtest.indicators import run_indicator_audit
from research.backtest.metrics import (aggregate_group, aligned_regime_benchmark,
                        block_bootstrap_ci, iid_bootstrap_ci,
                        stationary_bootstrap_ci)
from research.backtest.portfolio import _cost_params, run_portfolio
from research.backtest.runner import (_apply_bench_cost, _pair_rows, _simulate_with_boundary_purge,
                       _xg3_benchmarks, filter_window_signals,
                       xg4_subtrigger_diagnostics)
from research.backtest.signals import compute_indicators, sma_tdx, strategy_arrays
from tdx_engine import (SELL_NAME_RE, build_func_table, eval_formula_and_get_signal,
                        fn_sma)

COST_GROSS = dict(roundtrip_fee_pct=0.0, buy_fee_pct=0.0, sell_fee_pct=0.0,
                  slippage_one_way_bps=0.0)
COST_BASE = dict(roundtrip_fee_pct=0.20, buy_fee_pct=0.10, sell_fee_pct=0.10,
                 slippage_one_way_bps=10.0)


def make_sd(symbol, dates, closes, opens=None, highs=None, lows=None,
            raw_opens=None, raw_closes=None, raw_lows=None, refs=None,
            limit_pct=0.10, status="active", board="SH_MAIN", is_st=False,
            amount=None, volume=None, holders=50000.0, float_shares=5e8,
            f239=0.0, f264=0.0):
    dates = np.asarray(dates, dtype=int)
    c = np.asarray(closes, dtype=float)
    o = np.asarray(opens if opens is not None else closes, dtype=float)
    h = np.asarray(highs if highs is not None else np.maximum(o, c), dtype=float)
    l = np.asarray(lows if lows is not None else np.minimum(o, c), dtype=float)
    ro = np.asarray(raw_opens if raw_opens is not None else (o * 100), dtype=int)
    rc = np.asarray(raw_closes if raw_closes is not None else (c * 100), dtype=int)
    rl = np.asarray(raw_lows if raw_lows is not None else (l * 100), dtype=int)
    ref = np.asarray(refs if refs is not None else rc, dtype=int)
    n = len(dates)
    adj = dict(open_adj=o * 100.0, high_adj=h * 100.0, low_adj=l * 100.0,
               close_adj=c * 100.0, ref_raw=ref)
    raw = np.column_stack([ro, np.maximum(ro, rc), rl, rc])
    fin = dict(holders=np.full(n, holders), f239=np.full(n, f239),
               f264=np.full(n, f264), has_holder=np.ones(n, dtype=bool),
               report_date=np.full(n, 20200331, dtype=int))
    meta = dict(symbol=symbol, code=symbol[2:], name="*ST测试" if is_st else "测试",
                board=board, active_status=status, is_st_current=is_st,
                is_main=board in ("SH_MAIN", "SZ_MAIN"), is_legacy_board=True,
                is_active=(status == "active"))
    if limit_pct == "auto":
        lim = limit_pct_array(dates, board, None)
    else:
        lim = np.full(n, limit_pct, dtype=np.float32)
    return StockData(meta, dates, adj, raw,
                     np.full(n, 1e8 if amount is None else amount),
                     np.full(n, 5e6 if volume is None else volume),
                     np.full(n, float(float_shares)), fin, lim)


def sig(day, sym, priority=0):
    return dict(strategy="T", scope="mainboard", variant="baseline", variant_key="T",
                signal_date=day, symbol=sym, priority=priority,
                is_active=True, is_st_current=False, has_holder=True)


def xg4_trigger_arrays(n=80):
    closes = np.full(n, 12.0)
    closes[70] = 13.5
    closes[71] = 9.1
    closes[72] = 9.2
    opens = closes.copy()
    opens[72] = 9.0
    vols = np.full(n, 5e6)
    vols[72] = 8e6
    return closes, opens, vols


class R3Fix1StAndLimitTests(unittest.TestCase):
    def test_fix1_no_current_st_backfill_anywhere_and_limit_pct(self):
        n = 80
        dates = [20200101 + i for i in range(n)]
        closes, opens, vols = xg4_trigger_arrays(n)
        clean = make_sd("sh600001", dates, closes, opens=opens, limit_pct="auto", is_st=False)
        st_later = make_sd("sh600001", dates, closes, opens=opens, limit_pct="auto", is_st=True)
        clean.volume = vols
        st_later.volume = vols
        a_clean = strategy_arrays(clean, compute_indicators(clean))
        a_st = strategy_arrays(st_later, compute_indicators(st_later))
        # R5 pollution cleanup: current ST names never appear in any variant.
        for key in a_clean:
            self.assertNotIn("optimistic", key)
            self.assertNotIn("nonst", key)
            with self.subTest(variant=key):
                np.testing.assert_array_equal(a_clean[key], a_st[key])
        self.assertEqual(int(a_clean["XG4_main"].sum()), 1)
        self.assertEqual(int(a_st["XG4_main"].sum()), 1)
        # limit_pct: optimistic upper bound is 10%; conservative lower bound is
        # 5% before 2026-07-06 and collapses to 10% on/after 2026-07-06.
        self.assertTrue(np.all(limit_pct_array(np.array(dates), "SH_MAIN", None) == 0.10))
        self.assertTrue(np.all(limit_pct_array(np.array(dates), "SH_MAIN", None, "conservative") == 0.05))
        post = limit_pct_array(np.array([20260703, 20260706]), "SH_MAIN", None, "conservative")
        self.assertAlmostEqual(float(post[0]), 0.05)
        self.assertAlmostEqual(float(post[1]), 0.10)
        explicit = limit_pct_array(np.array(dates), "SH_MAIN", [dates[1]])
        self.assertAlmostEqual(float(explicit[1]), 0.05)
        self.assertAlmostEqual(float(explicit[0]), 0.10)
        # 2020 open +6% must not be rejected as limit-up
        d5 = dates[:5]
        sd = make_sd("sh600001", d5, [10.0, 10.6, 10.7, 10.8, 10.9],
                     opens=[10.0, 10.6, 10.7, 10.8, 10.9],
                     refs=[1000, 1000, 1060, 1070, 1080], limit_pct="auto", is_st=True)
        trades, _ = run_portfolio([sig(d5[0], "sh600001")], {"sh600001": sd},
                                  d5, d5[0], d5[-1], COST_GROSS, capacity=5, holding_days=3)
        self.assertEqual(trades[0]["entry_date"], d5[1])
        self.assertNotEqual(trades[0]["reason"], "limit_up/open")


class R3Fix2DelistedCoverageTests(unittest.TestCase):
    def test_fix2_delisted_and_f239_f264_coverage(self):
        con = sqlite3.connect(":memory:")
        con.executescript("""
            CREATE TABLE stocks(symbol TEXT, code TEXT, name TEXT, board TEXT,
                active_status TEXT, market TEXT);
            CREATE TABLE share_capital(symbol TEXT, date INTEGER, float_a_shares INTEGER,
                total_shares INTEGER, source TEXT);
            CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER,
                f314 REAL, f242 REAL, f239 REAL, f264 REAL);
            CREATE TABLE trading_calendar(date INTEGER PRIMARY KEY, is_trading INTEGER);
            CREATE TABLE daily_prices(symbol TEXT, date INTEGER, open_raw INTEGER,
                high_raw INTEGER, low_raw INTEGER, close_raw INTEGER,
                amount_yuan REAL, volume_shares INTEGER);
        """)
        con.executemany("INSERT INTO stocks VALUES(?,?,?,?,?,?)", [
            ("sh600001", "600001", "正常甲", "SH_MAIN", "active", "sh"),
            ("sh600002", "600002", "*ST乙", "SH_MAIN", "active", "sh"),
            ("sh600003", "600003", "退市丙", "SH_MAIN", "delisted", "sh"),
            ("sz000004", "000004", "退市丁", "SZ_MAIN", "delisted", "sz"),
            ("sz300005", "300005", "退市戊", "CHINEXT", "delisted", "sz"),
        ])
        con.executemany("INSERT INTO share_capital VALUES(?,?,?,?,?)", [
            ("sh600001", 20250101, 100_000_000, 120_000_000, "gbbq"),
            ("sh600003", 20200101, 80_000_000, 90_000_000, "gbbq"),
        ])
        con.executemany("INSERT INTO financials VALUES(?,?,?,?,?,?,?)", [
            ("sh600001", 20251231, 20260430, 260428.0, 50000.0, 100.0, 50.0),
            ("sh600003", 20191231, 20200430, 200428.0, 60000.0, 100.0, 50.0),
            ("sz000004", 20191231, 20200430, 200428.0, 0.0, 100.0, 50.0),
        ])
        con.executemany("INSERT INTO trading_calendar VALUES(?,1)", [(20200102,), (20200103,)])
        con.executemany("INSERT INTO daily_prices VALUES(?,?,?,?,?,?,?,?)", [
            ("sh600002", 20180102, 1000, 1010, 990, 1000, 1e8, 1000),
            ("sh600001", 20180102, 1000, 1010, 990, 1000, 1e8, 1000),
        ])
        con.commit()
        meta = load_stock_meta(con)
        fin_map = load_financials(con, 20261225)
        cov = coverage_stats(con, 20261225, meta, fin_map)
        con.close()
        self.assertEqual(cov["delisted_total"], 3)
        self.assertEqual(cov["delisted_gbbq_positive_symbols"], 1)
        self.assertAlmostEqual(cov["delisted_gbbq_positive_coverage"], round(1 / 3, 6))
        self.assertEqual(cov["delisted_f242_positive_symbols"], 1)
        self.assertAlmostEqual(cov["delisted_f242_positive_coverage"], round(1 / 3, 6))
        self.assertEqual(cov["f239_f264_both_symbols"], 3)
        self.assertEqual(cov["f239_f264_denominator"], 5)
        self.assertAlmostEqual(cov["f239_f264_both_coverage"], 0.6)
        self.assertEqual(cov["active_current_st_trading_2016_2020"], 1)
        self.assertIn("10%", cov["historical_st_limit_pct_rule"])
        self.assertIn("delisted_by_board", cov)

    def test_fix2_price_only_delisted_sensitivity_and_pairing(self):
        n = 80
        dates = [20200101 + i for i in range(n)]
        closes, opens, vols = xg4_trigger_arrays(n)
        active = make_sd("sh600001", dates, closes, opens=opens, status="active")
        delisted = make_sd("sh600002", dates, closes, opens=opens, status="delisted")
        active.volume = vols
        delisted.volume = vols
        a_act = strategy_arrays(active, compute_indicators(active))
        a_del = strategy_arrays(delisted, compute_indicators(delisted))
        self.assertEqual(int(a_act["XG4_price_only_all"].sum()), 1)
        self.assertEqual(int(a_act["XG4_price_only_active"].sum()), 1)
        self.assertEqual(int(a_del["XG4_price_only_all"].sum()), 1)
        self.assertEqual(int(a_del["XG4_price_only_active"].sum()), 0)
        # pairing differences are populated
        base = dict(strategy="XG4", scope="price_only", window="full_2016_2026",
                    cost_scenario="baseline", regime="all", capacity=5,
                    signals=10, completed_trades=5, net_mean_pct=2.0,
                    nav_total_return_pct=10.0, daily_eq_net_mean_pct=1.0)
        rows = [
            dict(base, variant_key="XG4_price_only_all", variant="delisted_sensitivity_all",
                 net_mean_pct=1.0, nav_total_return_pct=5.0, daily_eq_net_mean_pct=0.5),
            dict(base, variant_key="XG4_price_only_active", variant="delisted_sensitivity_active",
                 net_mean_pct=2.0, nav_total_return_pct=10.0, daily_eq_net_mean_pct=1.0),
        ]
        _pair_rows(rows)
        all_row = rows[0]
        self.assertEqual(all_row["paired_active_variant_key"], "XG4_price_only_active")
        self.assertAlmostEqual(all_row["delisted_sensitivity_gap_net_mean_pct"], -1.0)
        self.assertAlmostEqual(all_row["delisted_sensitivity_gap_nav_pct"], -5.0)
        self.assertEqual(all_row["delisted_sensitivity_gap_signals"], 0)
        self.assertEqual(rows[1]["paired_all_variant_key"], "XG4_price_only_all")


class R3Fix3DelistingAndWindowTests(unittest.TestCase):
    def test_fix3_temporary_suspension_resumes_and_real_delisting_forced(self):
        # CE-R2-02: 2018 suspension with later bars must NOT use 2024 delisted status
        cal = [20180101, 20180102, 20180103, 20180104, 20180105, 20180108]
        sd = make_sd("sh600001", [20180101, 20180102, 20180103, 20180105, 20180108],
                     [10.0, 10.0, 8.0, 15.0, 15.0], status="delisted")
        trades, _ = run_portfolio([sig(20180101, "sh600001")], {"sh600001": sd},
                                  cal, cal[0], cal[-1], COST_GROSS, capacity=5, holding_days=3)
        tr = trades[0]
        self.assertEqual(tr["exit_date"], 20180105)
        self.assertEqual(tr["reason"], "顺延")
        self.assertAlmostEqual(tr["net_return_pct"], 50.0, places=6)
        # true delisting: no later bars and non-active -> explicit 退市强平
        cal2 = [20260101, 20260102, 20260103, 20260104, 20260105]
        sd2 = make_sd("sh600002", cal2[:3], [10, 10, 8], status="delisted")
        trades2, _ = run_portfolio([sig(20260101, "sh600002")], {"sh600002": sd2},
                                   cal2, cal2[0], cal2[-1], COST_GROSS, capacity=5, holding_days=3)
        self.assertEqual(trades2[0]["status"], "退市强平")
        self.assertEqual(trades2[0]["reason"], "退市最后价")
        # R6-A4: exit_date is the NAV cash settlement date (d), while
        # last_trade_date records the final quoted session.
        self.assertEqual(trades2[0]["exit_date"], 20260104)
        self.assertEqual(trades2[0]["last_trade_date"], 20260103)
        self.assertEqual(trades2[0]["exit_price_date"], 20260103)

    def test_fix3_non_trading_window_end_does_not_crash(self):
        cal = [20231226, 20231227, 20231228, 20231229]
        sd = make_sd("sh600001", cal, [10.0, 10.0, 10.0, 10.0])
        trades, nav = run_portfolio([sig(20231226, "sh600001")], {"sh600001": sd},
                                    cal, 20231226, 20231231, COST_GROSS,
                                    capacity=5, holding_days=4)
        self.assertEqual(trades[0]["status"], "待退出")
        self.assertEqual(trades[0]["defer_days"], 0)
        self.assertEqual(trades[0]["holding_days"], 3)
        self.assertEqual(nav[-1]["date"], 20231229)


class R3Fix4PortfolioCostTests(unittest.TestCase):
    def test_fix4_dynamic_compounding_no_dust_and_no_overdraw(self):
        cal = [20260101, 20260102, 20260103, 20260104, 20260105, 20260106, 20260107]
        # (b) compounding: after 3x gain, next entry deploys all cash
        sd_win = make_sd("sh600010", cal, [10.0, 10.0, 30.0, 30.0, 30.0, 30.0, 30.0])
        sd_next = make_sd("sh600011", cal, [10.0] * 7)
        trades_b, nav_b = run_portfolio(
            [sig(20260101, "sh600010"), sig(20260104, "sh600011")],
            {"sh600010": sd_win, "sh600011": sd_next},
            cal, cal[0], cal[-1], COST_GROSS, capacity=1, holding_days=3)
        filled_b = [t for t in trades_b if t["entry_date"] is not None]
        self.assertGreater(filled_b[1]["slot_budget"], 2.9)
        self.assertLess(nav_b[4]["cash"] / nav_b[4]["nav"], 0.01)
        # (a) dust rejected by min lot threshold when cash << nav
        sd_fast = make_sd("sh600020", cal, [10.0, 10.0, 1000.0, 1000.0, 1000.0, 1000.0, 1000.0])
        sd_small = make_sd("sh600021", cal, [10.0] * 7)
        trades_a, nav_a = run_portfolio(
            [sig(20260101, "sh600020"), sig(20260104, "sh600021")],
            {"sh600020": sd_fast, "sh600021": sd_small},
            cal, cal[0], cal[-1], COST_GROSS, capacity=2, holding_days=10)
        second = [t for t in trades_a if t["symbol"] == "sh600021"][0]
        self.assertEqual(second["status"], "未买入")
        self.assertEqual(second["reason"], "insufficient_cash_min_lot")
        self.assertTrue(all(t.get("slot_budget") is None or t["slot_budget"] > 1e-4
                            for t in trades_a))
        self.assertTrue(all(r["cash"] >= -1e-12 for r in nav_a))
        # (c) min commission cannot overdraw cash / negative proceeds
        cal5 = cal[:5]
        sd_small2 = make_sd("sh600030", cal5, [10.0, 10.0, 1.0, 1.0, 1.0])
        trades_c, nav_c = run_portfolio(
            [sig(20260101, "sh600030")], {"sh600030": sd_small2},
            cal5, cal5[0], cal5[4], COST_BASE, capacity=1, holding_days=3,
            initial_capital=10.0, min_commission_yuan=5.0)
        tr = trades_c[0]
        self.assertGreaterEqual(tr["net_return_pct"], -100.0)
        self.assertLessEqual(tr["sell_fee_yuan"], tr["slot_budget"])
        self.assertTrue(all(r["cash"] >= -1e-12 and r["nav"] >= -1e-12 for r in nav_c))
        self.assertAlmostEqual(tr["net_return_pct"], -100.0, places=6)

    def test_fix4_cost_split_and_historical_stamp_duty(self):
        cost = DEFAULT_CONFIG["cost_scenarios"]["baseline"]
        buy_pre, sell_pre, slip = _cost_params(cost, 20230825)
        buy_post, sell_post, _ = _cost_params(cost, 20230828)
        self.assertAlmostEqual(buy_pre, buy_post)
        self.assertAlmostEqual(sell_pre - sell_post, 0.0005)
        self.assertAlmostEqual(slip, 0.001)
        flat10 = DEFAULT_CONFIG["cost_scenarios"]["stamp_flat_0_10"]
        flat05 = DEFAULT_CONFIG["cost_scenarios"]["stamp_flat_0_05"]
        _, s10_pre, _ = _cost_params(flat10, 20190102)
        _, s10_post, _ = _cost_params(flat10, 20240102)
        _, s05_pre, _ = _cost_params(flat05, 20190102)
        _, s05_post, _ = _cost_params(flat05, 20240102)
        self.assertAlmostEqual(s10_pre, s10_post)
        self.assertAlmostEqual(s05_pre, s05_post)
        self.assertAlmostEqual(s10_post - s05_post, 0.0005)
        # same trade exiting pre vs post 2023-08-28 pays different stamp duty
        cal = [20230824, 20230825, 20230828, 20230829, 20230830, 20230831]
        sd_pre = make_sd("sh600001", cal, [10.0] * 6)
        tr_pre, _ = run_portfolio([sig(20230824, "sh600001")], {"sh600001": sd_pre},
                                  cal, cal[0], cal[-1], cost, capacity=1, holding_days=2)
        # signal 0825 -> entry 0828, exit 0830 (post); compare with flat 0.10
        tr_post, _ = run_portfolio([sig(20230825, "sh600001")], {"sh600001": sd_pre},
                                   cal, cal[0], cal[-1], cost, capacity=1, holding_days=2)
        tr_flat, _ = run_portfolio([sig(20230825, "sh600001")], {"sh600001": sd_pre},
                                   cal, cal[0], cal[-1], flat10, capacity=1, holding_days=2)
        self.assertGreater(tr_post[0]["net_return_pct"], tr_flat[0]["net_return_pct"])


class R3Fix5MetricsTests(unittest.TestCase):
    def test_fix5_deferral_not_double_counted_and_pending_turnover(self):
        cal = [20260101, 20260102, 20260103, 20260104, 20260105, 20260106]
        sd = make_sd("sh600001", [20260101, 20260102, 20260103], [10.0, 10.0, 10.0])
        trades, nav = run_portfolio([sig(20260101, "sh600001")], {"sh600001": sd},
                                    cal, cal[0], cal[-1], COST_GROSS, capacity=5, holding_days=3)
        agg = aggregate_group(trades, nav, dict(total_return_pct=0.0, daily_returns={}), 5)
        self.assertEqual(trades[0]["defer_suspension"], 3)
        self.assertEqual(agg["defer_suspension"], 3)
        self.assertEqual(agg["pending"], 1)
        # pending: only buy leg counted (1.0 * budget / avg NAV)
        self.assertAlmostEqual(agg["turnover_total"], 0.2, places=6)
        # completed trade: 2.0 * budget / avg NAV
        cal2 = [20260101, 20260102, 20260103, 20260104, 20260105]
        sd2 = make_sd("sh600002", cal2, [10.0] * 5)
        trades2, nav2 = run_portfolio([sig(20260101, "sh600002")], {"sh600002": sd2},
                                      cal2, cal2[0], cal2[-1], COST_GROSS,
                                      capacity=5, holding_days=3)
        agg2 = aggregate_group(trades2, nav2, dict(total_return_pct=0.0, daily_returns={}), 5)
        self.assertAlmostEqual(agg2["turnover_total"], 0.4, places=6)


class R3Fix6BenchmarkPurgeTests(unittest.TestCase):
    def test_fix6_purge_uses_max_horizon_and_embargo_eval_start(self):
        cal = [20200101 + i for i in range(60)]
        recs = [{"signal_date": d, "symbol": "sh600001"} for d in cal]
        out, info = filter_window_signals(recs, "train_2016_2020", cal[0], cal[-1],
                                          cal, holding_days=5, purge_days=20, embargo_days=5)
        self.assertEqual(info["purge_horizon"], 20)
        self.assertEqual(info["purge_dropped"], 20)
        self.assertEqual(len(out), 40)
        self.assertIn("purge_tail_20d", info["rule"])
        out_v, info_v = filter_window_signals(recs, "valid_2021_2023", cal[0], cal[-1],
                                              cal, holding_days=5, purge_days=20, embargo_days=20)
        self.assertEqual(info_v["embargo_dropped"], 20)
        self.assertEqual(info_v["eval_start"], cal[20])
        self.assertEqual(info_v["purge_dropped"], 20)
        self.assertEqual(len(out_v), 20)

    def test_fix6_bench_cost_ir_and_maxdd_and_regime_alignment(self):
        cal = [20200101 + i for i in range(5)]
        idx = {d: v for d, v in zip(cal, [100.0, 99.0, 98.0, 99.0, 97.0])}
        bench0 = benchmark_window_local(idx, cal)
        bench_cost = _apply_bench_cost(bench0, dict(roundtrip_fee_pct=1.0,
                                                    slippage_one_way_bps=0.0))
        raw_d1 = [bench0["daily_returns"][d] for d in cal[1:]]
        cost_d1 = [bench_cost["daily_returns"][d] for d in cal[1:]]
        self.assertNotEqual(raw_d1, cost_d1)
        self.assertNotEqual(bench_cost["maxdd_pct"], bench0["maxdd_pct"])
        self.assertLess(bench_cost["total_return_pct"], bench0["total_return_pct"])
        bench_slip = _apply_bench_cost(bench0, dict(roundtrip_fee_pct=1.0,
                                                    slippage_one_way_bps=10.0))
        self.assertLess(bench_slip["total_return_pct"], bench_cost["total_return_pct"])
        reg = {cal[0]: "strong", cal[1]: "weak", cal[2]: "strong", cal[3]: "weak", cal[4]: "strong"}
        aligned_s = aligned_regime_benchmark(bench0, reg, "strong", cal)
        aligned_w = aligned_regime_benchmark(bench0, reg, "weak", cal)
        # R4-FIX-1 / R5: exposure on day i uses prior-session regime(d_{i-1}).
        self.assertAlmostEqual(aligned_s["total_return_pct"],
                               ((1 + bench0["daily_returns"][cal[1]])
                                * (1 + bench0["daily_returns"][cal[3]]) - 1) * 100, places=6)
        self.assertAlmostEqual(aligned_w["total_return_pct"],
                               ((1 + bench0["daily_returns"][cal[2]])
                                * (1 + bench0["daily_returns"][cal[4]]) - 1) * 100, places=6)
        # Same-day regime(d) selection (R3 lookahead) would be different:
        wrong_s = ((1 + bench0["daily_returns"][cal[2]])
                   * (1 + bench0["daily_returns"][cal[4]]) - 1) * 100
        self.assertAlmostEqual(wrong_s, aligned_w["total_return_pct"], places=6)
        self.assertNotAlmostEqual(aligned_s["total_return_pct"], wrong_s, places=2)
        # Costed T-1 benchmark charges switch legs; gross fields kept for comparison.
        c = dict(roundtrip_fee_pct=0.20, buy_fee_pct=0.10, sell_fee_pct=0.10,
                 slippage_one_way_bps=10.0)
        aligned_sc = aligned_regime_benchmark(bench0, reg, "strong", cal, cost=c)
        self.assertTrue(aligned_sc["cost_applied"])
        self.assertGreater(aligned_sc["entries"], 0)
        self.assertGreater(aligned_sc["exits"], 0)
        self.assertLess(aligned_sc["total_return_pct"], aligned_sc["gross_total_return_pct"])
        self.assertAlmostEqual(
            aligned_sc["gross_total_return_pct"],
            ((1 + bench0["daily_returns"][cal[1]])
             * (1 + bench0["daily_returns"][cal[3]]) - 1) * 100, places=6)

    def test_fix6_xg3_aligned_benchmark_excludes_post_exit_days(self):
        days = [20261218, 20261221, 20261222, 20261223, 20261224, 20261225]
        idx_close = {20261218: 4000.0, 20261221: 3970.0, 20261222: 3960.0,
                     20261223: 3950.0, 20261224: 3930.0, 20261225: 3920.0}
        idx_bars = {
            20261218: dict(open=3990.0, close=4000.0),
            20261221: dict(open=3980.0, close=3970.0),
            20261222: dict(open=3965.0, close=3960.0),
            20261223: dict(open=3955.0, close=3950.0),
            20261224: dict(open=3935.0, close=3930.0),
            20261225: dict(open=3925.0, close=3920.0),
        }
        aligned, prev_cc = _xg3_benchmarks(idx_bars, idx_close, days, 20261218,
                                           20261221, 20261223, COST_GROSS)
        self.assertAlmostEqual(aligned["total_return_pct"], (3950 / 3980 - 1) * 100, places=6)
        self.assertAlmostEqual(prev_cc["total_return_pct"], (3950 / 4000 - 1) * 100, places=6)
        self.assertEqual(sorted(k for k in aligned["daily_returns"] if k > 20261218),
                         [20261221, 20261222, 20261223])
        self.assertNotIn(20261224, aligned["daily_returns"])
        self.assertNotIn(20261225, aligned["daily_returns"])
        self.assertAlmostEqual(aligned["daily_returns"][20261221],
                               (3970 / 3980 - 1), places=9)

    def test_fix6_deferred_exit_crossing_fold_is_purged(self):
        cal = [20260101 + i for i in range(10)]
        sd = make_sd("sh600001", cal[:3], [10.0, 10.0, 10.0])
        sim = _simulate_with_boundary_purge(
            [sig(cal[0], "sh600001")], {"sh600001": sd}, cal, cal[0], cal[-1],
            COST_GROSS, 3, 5, dict(allocation_mode="dynamic_free_slots",
                                   min_entry_slot_ratio=0.10, min_commission_yuan=None),
            purge_enabled=True)
        self.assertEqual(sim["purged"], 1)
        self.assertEqual(sim["unresolved_pending"], 0)
        self.assertEqual([t for t in sim["trades"] if t["status"] == "待退出"], [])
        sim_keep = _simulate_with_boundary_purge(
            [sig(cal[0], "sh600001")], {"sh600001": sd}, cal, cal[0], cal[-1],
            COST_GROSS, 3, 5, dict(allocation_mode="dynamic_free_slots",
                                   min_entry_slot_ratio=0.10, min_commission_yuan=None),
            purge_enabled=False)
        self.assertEqual(sim_keep["purged"], 0)
        self.assertEqual(sim_keep["trades"][0]["status"], "待退出")

    def test_fix6_pure_regime_metrics(self):
        cal = [20260101 + i for i in range(6)]
        sd = make_sd("sh600001", cal, [10.0, 10.0, 11.0, 12.0, 12.0, 12.0])
        trades, nav = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                                    cal, cal[0], cal[-1], COST_GROSS, capacity=1, holding_days=5)
        reg = {cal[0]: "strong", cal[1]: "strong", cal[2]: "weak", cal[3]: "strong",
               cal[4]: "weak", cal[5]: "strong"}
        bench = dict(daily_returns={d: 0.0 for d in cal}, total_return_pct=0.0,
                     maxdd_pct=0.0, rule="same_regime_day_csi300_else_cash")
        agg = aggregate_group(trades, nav, bench, 1, regime="strong", regime_by_date=reg)
        # R4-FIX-1: holding-day stats use open_positions>0 (cal1..cal4), not
        # same-day regime(d) truncation.
        self.assertEqual(agg["pure_regime_days"], 4)
        self.assertEqual(agg["cond_regime_holding_days"], 4)
        self.assertIsNotNone(agg["pure_regime_nav_cum_pct"])
        self.assertIsNotNone(agg["pure_regime_bootstrap_cum_ci_low"])
        self.assertIsNotNone(agg["cond_regime_benchmark_t1_gross_cum_pct"])


def benchmark_window_local(index_close, cal_window):
    from research.backtest.metrics import benchmark_window
    return benchmark_window(index_close, cal_window)


class R3Fix7BootstrapTests(unittest.TestCase):
    def test_fix7_stationary_and_iid_bootstrap_and_ci_fields(self):
        r = np.array([0.01, -0.02, 0.015, 0.005, -0.01, 0.02, 0.0, -0.005, 0.03, -0.01])
        a = stationary_bootstrap_ci(r, mean_block_length=3, resamples=200, seed=11)
        b = stationary_bootstrap_ci(r, mean_block_length=3, resamples=200, seed=11)
        self.assertEqual(a, b)
        self.assertEqual(a["method"], "stationary_bootstrap")
        self.assertLessEqual(a["cumulative_pct_ci"][0], a["cumulative_pct_ci"][1])
        i1 = iid_bootstrap_ci(r, resamples=200, seed=11)
        i2 = iid_bootstrap_ci(r, resamples=200, seed=11)
        self.assertEqual(i1, i2)
        self.assertEqual(i1["method"], "iid_signal_day")
        self.assertNotEqual(i1["cumulative_pct_ci"], a["cumulative_pct_ci"])
        legacy = block_bootstrap_ci(r, block_length=2, resamples=100, seed=7)
        self.assertEqual(legacy["method"], "stationary_bootstrap")
        cal = [20260101 + i for i in range(8)]
        sd = make_sd("sh600001", cal, [10.0, 10.0, 10.5, 11.0, 10.8, 11.2, 11.0, 11.5])
        trades, nav = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                                    cal, cal[0], cal[-1], COST_GROSS, capacity=1, holding_days=4)
        agg = aggregate_group(
            trades, nav, dict(total_return_pct=0.0, daily_returns={d: 0.0 for d in cal}),
            1, bootstrap_cfg={"resamples": 120, "block_length": 3, "seed": 5,
                              "method": "stationary", "batch_method": "iid_signal_day"})
        self.assertEqual(agg["bootstrap_method"], "stationary_bootstrap")
        self.assertEqual(agg["bootstrap_batch_method"], "iid_signal_day")
        self.assertIsNotNone(agg["bootstrap_nav_cum_ci_low"])
        self.assertIsNotNone(agg["bootstrap_nav_sharpe_ci_low"])
        self.assertIsInstance(agg["bootstrap_nav_cum_ci_crosses_zero"], bool)


class R3Fix8IndicatorEngineTests(unittest.TestCase):
    def test_fix8_sell_name_regex_and_i02_panel_and_snapshot_warning(self):
        for label in ("▼风控", "▼高抛", "▼破防守", "▼顶背", "▼顶背止盈", "▼破位风控", "▼对子顶卖出"):
            self.assertTrue(SELL_NAME_RE.search(label), label)
        # CE-R2-06: 10-stock panel, I02 default must not grab a sell label
        code = (_ROOT / "01_个股与ETF指标/02_个股深坑超跌副图.txt").read_text(encoding="utf-8")
        T, S = 600, 10
        t = np.arange(T, dtype=float)
        base_px = 20 + 3 * np.sin(t / 17) + 0.01 * t
        drop = np.where((t > 300) & (t < 380), -8 * (t - 300) / 80, 0)
        c1 = np.maximum(3, base_px + drop)
        o1 = c1 * (1 + 0.01 * np.sin(t / 7))
        h1 = np.maximum(o1, c1) * 1.02
        l1 = np.minimum(o1, c1) * 0.98
        v1 = 1e6 * (1 + 0.5 * np.sin(t / 11) ** 2)
        a1 = c1 * v1
        shape = (T, S)
        env = {
            "C": np.tile(c1[:, None], (1, S)), "CLOSE": np.tile(c1[:, None], (1, S)),
            "O": np.tile(o1[:, None], (1, S)), "OPEN": np.tile(o1[:, None], (1, S)),
            "H": np.tile(h1[:, None], (1, S)), "HIGH": np.tile(h1[:, None], (1, S)),
            "L": np.tile(l1[:, None], (1, S)), "LOW": np.tile(l1[:, None], (1, S)),
            "V": np.tile(v1[:, None], (1, S)), "VOL": np.tile(v1[:, None], (1, S)),
            "AMOUNT": np.tile(a1[:, None], (1, S)),
        }
        funcs = build_func_table(shape, [f"60000{i}" for i in range(S)], ["测试"] * S,
                                 np.repeat(np.arange(1, T + 1)[:, None], S, axis=1))
        mask = np.ones(shape, dtype=bool)
        sig_default, status_default = eval_formula_and_get_signal(code, env, funcs, shape, mask)
        default_name = sig_default[0] if sig_default else None
        self.assertFalse(bool(default_name and SELL_NAME_RE.search(default_name)), default_name)
        self.assertFalse(bool(default_name and any(k in default_name for k in ("风控", "高抛", "破防守"))))
        sell_sig, sell_status = eval_formula_and_get_signal(
            code, env, funcs, shape, mask, target_signal="SELL_BRK")
        self.assertEqual(sell_status, "OK")
        self.assertGreater(int(sell_sig[1].sum()), 0)
        # NAMELIKE / NAMEINCLUDE are non-PIT snapshot references
        close = np.arange(1.0, 61.0)[:, None]
        base = {"C": close, "CLOSE": close, "O": close, "OPEN": close,
                "H": close, "HIGH": close, "L": close, "LOW": close,
                "V": np.ones((60, 1)), "VOL": np.ones((60, 1)),
                "AMOUNT": np.ones((60, 1))}
        f60 = build_func_table((60, 1), ["600001"], ["测试"], np.arange(1, 61)[:, None])
        snap, snap_status = eval_formula_and_get_signal(
            "XG:NAMELIKE('ST') OR NAMEINCLUDE('退市');", base, f60, (60, 1), np.ones((60, 1), dtype=bool))
        self.assertIsNone(snap)
        self.assertIn("NAMELIKE", snap_status)
        self.assertIn("NAMEINCLUDE", snap_status)

    def test_fix8_indicator_matrix_real_cores_and_ce_r2_09(self):
        res = run_indicator_audit(None)
        by_key = {x["key"]: x for x in res["indicators"]}
        for key, item in by_key.items():
            with self.subTest(key=key):
                self.assertTrue(item["prefix_invariant"], key)
                self.assertTrue(item["changing_values_confirmed"], key)
                self.assertTrue(item["false_positive_filter_confirmed"], key)
                self.assertTrue(item["namelike_snapshot_intercept_test"]["confirmed"], key)
                self.assertIn("未验收", item["tdx_client_compile"])
        self.assertEqual(by_key["I01"]["core_subformula"]["targets"]["TECHBUY"]["full_count"], 1)
        self.assertEqual(by_key["I01"]["core_subformula"]["targets"]["SELL_DEF"]["full_count"], 1)
        self.assertEqual(by_key["I01"]["core_subformula"]["targets"]["FLAG_OBS"]["full_count"], 1)
        for tgt in ("PASS", "PREFER", "SCORE_GT_60"):
            cnt = by_key["I04"]["core_subformula"]["targets"][tgt]["full_count"]
            self.assertTrue(0 < cnt < 600, (tgt, cnt))
        self.assertTrue(by_key["I04"]["core_subformula"]["all_changing"])
        self.assertGreater(by_key["I02"]["explicit_sell_target_check"]["count"], 0)
        self.assertTrue(by_key["I01"]["pt_ok_tqflag_conflict_test"]["mutual_exclusion_confirmed"])
        # CE-R2-09: pandas sma_tdx leading-NaN parity with tdx_engine.fn_sma
        x = np.array([np.nan] * 12 + [10.0, 20.0, 30.0, 40.0, 50.0, 60.0])
        diff = float(np.nanmax(np.abs(sma_tdx(x, 3, 2) - fn_sma(x[:, None], 3, 2)[:, 0])))
        self.assertLess(diff, 1e-12)


class R3Fix9InfraTests(unittest.TestCase):
    def test_fix9_gpcw_series_uses_known_not_report_date(self):
        con = sqlite3.connect(":memory:")
        con.executescript("""
            CREATE TABLE share_capital(symbol TEXT, date INTEGER, float_a_shares INTEGER,
                total_shares INTEGER, source TEXT);
            CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER, f314 REAL);
        """)
        con.executemany("INSERT INTO share_capital VALUES(?,?,?,?,?)", [
            ("sh600001", 20250101, 50_000_000, 60_000_000, "gbbq"),
            ("sh600001", 20250331, 90_000_000, 95_000_000, "gpcw"),
        ])
        con.execute("INSERT INTO financials VALUES('sh600001',20250331,20250430,250428.0)")
        con.commit()
        from pit import load_share_capital_series
        series = load_share_capital_series(con, 20250510, allow_gpcw=True)["sh600001"]
        con.close()
        gpcw = [r for r in series if r["source"] == "gpcw"][0]
        self.assertEqual(gpcw["date"], 20250430)
        self.assertEqual(gpcw["known"], 20250430)
        self.assertEqual(gpcw["report_date"], 20250331)
        caps = cap_arrays([20250320, 20250410, 20250505], series)
        np.testing.assert_allclose(caps, [50_000_000.0, 50_000_000.0, 90_000_000.0])

    def test_fix9_config_collection_mapping_replaced_not_merged(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "cfg.json"
            p.write_text(
                '{"windows":{"full_2016_2026":[20160101,20261225]},'
                '"cost_scenarios":{"baseline":{"label":"only","roundtrip_fee_pct":0.2,'
                '"buy_fee_pct":0.1,"sell_fee_pct":0.1,"slippage_one_way_bps":10}},'
                '"capacities":[5]}', encoding="utf-8")
            cfg = load_config(p)
        self.assertEqual(list(cfg["windows"].keys()), ["full_2016_2026"])
        self.assertEqual(list(cfg["cost_scenarios"].keys()), ["baseline"])
        self.assertEqual(cfg["capacities"], [5])
        default = load_config()
        self.assertEqual(len(default["windows"]), 6)
        self.assertGreaterEqual(len(default["cost_scenarios"]), 7)

    def test_fix9_signal_close_uses_same_causal_adjust_on_ex_date(self):
        import simulate
        import backtest_truthfulness as bt
        con = sqlite3.connect(":memory:")
        con.executescript("""
            CREATE TABLE daily_prices(symbol TEXT, date INTEGER, open_raw INTEGER,
                high_raw INTEGER, low_raw INTEGER, close_raw INTEGER, volume_shares INTEGER);
            CREATE TABLE adjust_events(symbol TEXT, date INTEGER, source TEXT,
                seq INTEGER, m_factor REAL, c_amount REAL);
        """)
        con.executemany("INSERT INTO daily_prices VALUES(?,?,?,?,?,?,?)", [
            ("sh600001", 20261218, 2000, 2010, 1990, 2000, 1_000_000),
            ("sh600001", 20261221, 1050, 1060, 1040, 1050, 1_000_000),
            ("sh600001", 20261222, 1050, 1060, 1040, 1050, 1_000_000),
            ("sh600001", 20261223, 1050, 1060, 1040, 1050, 1_000_000),
        ])
        con.execute("INSERT INTO adjust_events VALUES('sh600001',20261221,'gbbq',0,2.0,0.0)")
        con.commit()
        sig_adj = bt.signal_close_adjusted(con, "sh600001", 20261218, 20261225)
        quotes = simulate.load_quotes(con, "sh600001", 20261218, 20261225)
        con.close()
        self.assertAlmostEqual(sig_adj, 2000.0)
        self.assertAlmostEqual(quotes[20261221][0], 2100.0)  # open_adj = 1050 * 2
        df = pd.DataFrame([dict(take_profit=0, status="到期", reason="到期")])
        rows, counts = bt.execution_alignment_rows(
            df, ["sh600001"], {"sh600001": quotes}, 20261218,
            [20261221, 20261222, 20261223], {"sh600001": sig_adj})
        vals = {r[0]: r[1] for r in rows}
        self.assertEqual(vals["overnight_gap_mean_pct"], "5.0000")
        self.assertEqual(counts["observed"], 1)


class R3Fix10DiagnosticsTests(unittest.TestCase):
    def test_fix10_xg4_subtrigger_diagnostics_aggregate_only(self):
        cal = [20240102 + i for i in range(30)]
        closes = np.full(30, 10.0)
        closes[10] = 12.0
        sd = make_sd("sh600001", cal, closes, amount=1e8)
        sd_exec = sd.to_exec()
        signals = []
        for v in ("XG4_S_HALVE", "XG4_S_DROP2", "XG4_S_GAPUP"):
            signals.append(dict(strategy="XG4", scope="legacy", variant=v,
                                variant_key=v, kind="sub_trigger",
                                signal_date=cal[10], symbol="sh600001",
                                is_active=True, is_st_current=False, has_holder=True,
                                board="SH_MAIN"))
        scan = dict(signals=signals, stock_map={"sh600001": sd_exec}, calendar=cal)
        rows = []
        for v in ("XG4_S_HALVE", "XG4_S_DROP2", "XG4_S_GAPUP"):
            for w in ("full_2016_2026", "train_2016_2020", "valid_2021_2023", "test_2024_2026"):
                rows.append(dict(variant_key=v, window=w, regime="all", cost_scenario="baseline",
                                 signals=1, completed_trades=1, net_mean_pct=-1.0,
                                 gross_mean_pct=-0.5, cost_drag_mean_pct=0.5,
                                 nav_total_return_pct=-1.0, unfilled_reasons="", low_sample=True))
        out = xg4_subtrigger_diagnostics(scan, {}, rows)
        self.assertEqual(len(out), 12)
        by = {(r["variant_key"], r["period"]): r for r in out}
        item = by[("XG4_S_HALVE", "2024_2026")]
        self.assertEqual(item["signals"], 1)
        self.assertIsNotNone(item["amount_pctile_250d_median"])
        self.assertIsNotNone(item["next_day_gap_median_pct"])
        self.assertEqual(item["attribution_net_mean_pct"], -1.0)
        for r in out:
            self.assertNotIn("symbol", r)
            self.assertNotIn("sh600001", str(r))


if __name__ == "__main__":
    unittest.main()
