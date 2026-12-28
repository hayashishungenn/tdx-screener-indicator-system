"""R5 regression suite: P1/P2 closure, rule versions, raw execution and CLI contracts."""
import csv
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

_ROOT = Path(__file__).resolve().parents[2]
_HERE = Path(__file__).resolve().parent
for _p in (_ROOT, _HERE, _ROOT / "research", _ROOT / "research" / "weekly"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
for _p in (_ROOT / "research" / "weekly" / "screen" / "mainboard", _ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from test_r3_fixes import COST_BASE, COST_GROSS, make_sd, sig, xg4_trigger_arrays  # noqa: E402
from test_r1_cli import build_db, make_config, sha  # noqa: E402
from research.backtest.config import DEFAULT_CONFIG, load_config  # noqa: E402
from research.backtest.data import StockData, connect_ro, pit_fin_arrays  # noqa: E402
from research.backtest.metrics import (aggregate_group, aligned_regime_benchmark,  # noqa: E402
                        benchmark_window)
from research.backtest.portfolio import (_buy_fill, _cost_components, _cost_params,  # noqa: E402
                          _sell_fill, limit_price_cents, run_portfolio)
from research.backtest.runner import (build_walk_forward_folds, evaluate_walk_forward,  # noqa: E402
                       experiment_registry, filter_window_signals,
                       limit_policy_sensitivity)
from research.backtest.rules import (build_rule_registry, exrights_rule, fee_rule,  # noqa: E402
                      limit_pct_array, limit_policy)
from research.backtest.signals import (PRICE_ONLY_FORBIDDEN_ATTRS, _PriceOnlyView,  # noqa: E402
                        compute_indicators, strategy_arrays)
from research.backtest.strategy_matrix import run_strategy_matrix  # noqa: E402

CLI = _ROOT / "research_cli.py"


def _run_cli(args, env_extra=None):
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if env_extra:
        env.update(env_extra)
    return subprocess.run([sys.executable, "-B", str(CLI)] + [str(a) for a in args],
                          cwd=str(_ROOT), env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def _read_csv(path):
    with Path(path).open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


class R5P1RegimeTests(unittest.TestCase):
    def test_p1_1_t_minus_1_regime_switch_cost_and_carryover_conservation(self):
        days = [20240101, 20240102, 20240103, 20240104, 20240105]
        rets = {days[1]: 0.10, days[2]: 0.10, days[3]: -0.10, days[4]: 0.05}
        bench = dict(daily_returns=rets, gross_daily_returns=rets,
                     total_return_pct=((1.10 * 1.10 * 0.90 * 1.05) - 1) * 100,
                     gross_total_return_pct=((1.10 * 1.10 * 0.90 * 1.05) - 1) * 100,
                     maxdd_pct=-10.0, rule="fixture")
        # state flips exactly on the large up day: regime(d1)=strong, d2=weak, d3=strong, d4=weak
        reg = {days[0]: "weak", days[1]: "strong", days[2]: "weak",
               days[3]: "strong", days[4]: "weak"}
        strong = aligned_regime_benchmark(bench, reg, "strong", days, cost=COST_BASE)
        # T-1: expose on d2 (prev d1 strong) and d4 (prev d3 strong)
        gross_expected = ((1 + rets[days[2]]) * (1 + rets[days[4]]) - 1) * 100
        self.assertAlmostEqual(strong["gross_total_return_pct"], gross_expected, places=6)
        self.assertNotAlmostEqual(strong["gross_total_return_pct"],
                                  ((1 + rets[days[1]]) * (1 + rets[days[3]]) - 1) * 100, places=2)
        self.assertEqual(strong["entries"], 2)
        self.assertEqual(strong["exits"], 2)
        self.assertTrue(strong["cost_applied"])
        self.assertLess(strong["total_return_pct"], strong["gross_total_return_pct"])
        self.assertEqual(strong["rule"], "causal_t_minus_1_regime_close_else_cash_switch_cost")
        # Cross-state carryover attribution and strict conservation
        cal = [20260101 + i for i in range(8)]
        sd = make_sd("sh600001", cal, [10, 10, 11, 12, 13, 12, 14, 15])
        trades, nav = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                                    cal, cal[0], cal[-1], COST_GROSS, capacity=1, holding_days=7)
        reg2 = {cal[0]: "strong", cal[1]: "weak", cal[2]: "weak", cal[3]: "strong",
                cal[4]: "weak", cal[5]: "strong", cal[6]: "weak", cal[7]: "strong"}
        bench2 = dict(daily_returns={d: 0.0 for d in cal}, total_return_pct=0.0,
                      maxdd_pct=0.0, rule="fixture")
        agg = aggregate_group(trades, nav, bench2, 1, regime="strong", regime_by_date=reg2)
        self.assertIsNotNone(agg["pnl_attr_cross_state_carryover_pct"])
        self.assertGreater(agg["pnl_attr_cross_state_carryover_pct"], 0.0)
        self.assertAlmostEqual(agg["pnl_attr_total_pct"], agg["nav_total_return_pct"], places=4)
        self.assertAlmostEqual(agg["pnl_attr_sum_pct"], agg["pnl_attr_total_pct"], places=6)
        self.assertAlmostEqual(agg["pnl_attr_residual_pct"], 0.0, places=6)
        self.assertAlmostEqual(
            agg["pnl_attr_strong_pct"] + agg["pnl_attr_weak_pct"]
            + agg["pnl_attr_unknown_pct"] + agg["pnl_attr_cross_state_carryover_pct"],
            agg["pnl_attr_total_pct"], places=4)
        # Full conditional portfolio keeps the full path (not truncated at flip)
        agg_all = aggregate_group(trades, nav, bench2, 1, regime="all", regime_by_date=reg2)
        self.assertEqual(agg_all["pnl_attr_cross_state_carryover_pct"], 0.0)
        self.assertAlmostEqual(agg_all["pnl_attr_sum_pct"], agg_all["pnl_attr_total_pct"], places=6)
        self.assertAlmostEqual(agg_all["nav_total_return_pct"], agg["nav_total_return_pct"], places=4)


class R5P1OpenLeakTests(unittest.TestCase):
    def test_p1_2_open_matching_ignores_same_day_close(self):
        cal = [20260101, 20260102, 20260103, 20260104]

        def build(close_b):
            rb = int(round(close_b * 100))
            b = make_sd("sh600002", cal, [10, close_b, close_b, close_b],
                        opens=[10, 10, 10, 10], refs=[1000, 1000, rb, rb])
            c = make_sd("sh600003", cal, [10, 10, 10, 10], opens=[10, 10, 10, 10],
                        refs=[1000, 1000, 1000, 1000])
            return {"sh600002": b, "sh600003": c}

        sigs = [sig(cal[0], "sh600002", priority=0),
                sig(cal[0], "sh600003", priority=1)]
        tr_up, nav_up = run_portfolio(sigs, build(12.0), cal, cal[0], cal[-1],
                                      COST_GROSS, capacity=2, holding_days=2,
                                      min_entry_slot_ratio=0.95)
        tr_dn, nav_dn = run_portfolio(sigs, build(8.0), cal, cal[0], cal[-1],
                                      COST_GROSS, capacity=2, holding_days=2,
                                      min_entry_slot_ratio=0.95)
        key_fields = ("symbol", "status", "entry_date", "slot_budget", "entry_shares",
                      "entry_price_raw", "buy_fee_yuan", "slot_target")
        for a, b in zip(tr_up, tr_dn):
            for f in key_fields:
                self.assertEqual(a.get(f), b.get(f), (a.get("symbol"), f))
        c_up = next(t for t in tr_up if t["symbol"] == "sh600003")
        c_dn = next(t for t in tr_dn if t["symbol"] == "sh600003")
        self.assertEqual(c_up["entry_date"], cal[1])
        self.assertEqual(c_dn["entry_date"], cal[1])
        self.assertEqual(c_up["stage_isolation"], "preopen_snapshot_then_open_fill")
        # The poisoned close really changes end-of-day NAV, proving the test bites.
        self.assertNotAlmostEqual(nav_up[1]["nav"], nav_dn[1]["nav"], places=3)

    def test_p1_2_stage_snapshot_excludes_new_entry_close(self):
        # One entry at T+1 open; day-end NAV must use close, but slot_target was
        # frozen from pre-open NAV (initial capital) not from any later close.
        cal = [20260101, 20260102, 20260103]
        sd = make_sd("sh600001", cal, [10, 10, 20], opens=[10, 10, 20])
        trades, nav = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                                    cal, cal[0], cal[-1], COST_GROSS, capacity=1,
                                    holding_days=2)
        self.assertAlmostEqual(trades[0]["slot_target"], 1.0, places=9)
        self.assertAlmostEqual(nav[0]["preopen_nav"], 1.0, places=9)
        self.assertAlmostEqual(nav[0]["nav"], 1.0, places=9)
        self.assertAlmostEqual(nav[-1]["nav"], 2.0, places=9)


class R5P1NarrowWindowTests(unittest.TestCase):
    def test_p1_3_narrowed_windows_never_keyerror(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            asof = 20261231
            db = root / "s.db"
            build_db(db, asof, 20261229)
            cases = [
                {"last_500d": [20250101, asof]},
                {"last_1000d": [20250101, asof]},
                {"valid_2021_2023": [20260701, 20260930]},
                {"tiny_custom": [20261220, 20261226]},
            ]
            for i, windows in enumerate(cases):
                cfg = make_config(asof)
                cfg["windows"] = windows
                cfg["max_defer_days"] = 2
                cfg["walk_forward"] = {"enabled": False}
                cp = root / f"c{i}.json"
                cp.write_text(json.dumps(cfg), encoding="utf-8")
                out = root / f"out{i}"
                r = _run_cli(["--db", db, "--asof", asof, "--config", cp,
                              "--out", out, "--skip-xg3"])
                self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
                self.assertTrue((out / "summary_by_strategy_scope_window_cost_regime.csv").exists())
                self.assertIn("not_applicable", (out / "walk_forward_status.json").read_text(encoding="utf-8"))
                cap = _read_csv(out / "capacity_sensitivity.csv")
                if cap:
                    self.assertTrue(all(row["window"] == list(windows)[0] for row in cap))
                snap = json.loads((out / "config_snapshot.json").read_text(encoding="utf-8"))
                self.assertEqual(list(snap["windows"].keys()), list(windows.keys()))
                summary = _read_csv(out / "summary_by_strategy_scope_window_cost_regime.csv")
                if summary:
                    self.assertTrue(all(row["window"] in windows for row in summary))
                # no output file may reference the hard-coded full-history key
                for p in out.iterdir():
                    if p.name == "config_snapshot.json":
                        continue
                    self.assertNotIn("full_2016_2026", p.read_text(encoding="utf-8", errors="ignore"),
                                     p.name)


class R5P2ShareCapitalTests(unittest.TestCase):
    def test_p2_1_priority_new_gbbq_beats_stale_gpcw_and_conflicts_unknown(self):
        from pit import load_latest_share_capital, load_share_capital_series
        con = sqlite3.connect(":memory:")
        con.executescript("""
            CREATE TABLE share_capital(symbol TEXT, date INTEGER, float_a_shares INTEGER,
                total_shares INTEGER, source TEXT, seq INTEGER);
            CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER, f314 REAL);
        """)
        con.executemany("INSERT INTO share_capital VALUES(?,?,?,?,?,?)", [
            ("a", 20240201, 150_000_000, 160_000_000, "gbbq", 0),
            ("a", 20231231, 100_000_000, 110_000_000, "gpcw", 0),
            ("a", 20240630, 160_000_000, 170_000_000, "gpcw", 0),
            ("b", 20250101, 100_000_000, 110_000_000, "gbbq", 0),
            ("b", 20250101, 120_000_000, 130_000_000, "gbbq", 0),
            ("c", 20250101, 100_000_000, 110_000_000, "gbbq", 1),
            ("c", 20250101, 110_000_000, 120_000_000, "gbbq", 2),
        ])
        con.executemany("INSERT INTO financials VALUES(?,?,?,?)", [
            ("a", 20231231, 20240430, 240428.0),
            ("a", 20240630, 20240830, 240828.0),
        ])
        con.commit()
        anomalies = []
        series = load_share_capital_series(con, 20250510, allow_gpcw=True,
                                           anomalies_out=anomalies)
        # stale 2023 annual gpcw visible 20240430 must not override 20240201 gbbq
        self.assertEqual(series["a"][0]["date"], 20240201)
        self.assertEqual(series["a"][0]["float_a_shares"], 150_000_000)
        self.assertFalse(any(r["source"] == "gpcw" and r["report_date"] == 20231231
                             for r in series["a"]))
        # newer report period 2024H1 visible 20240830 is adopted
        self.assertTrue(any(r["source"] == "gpcw" and r["report_date"] == 20240630
                            and r["date"] == 20240830 and r["float_a_shares"] == 160_000_000
                            for r in series["a"]))
        # same-date conflicting gbbq with no seq -> unknown + anomaly
        b_rows = series["b"]
        self.assertEqual(b_rows[-1]["status"], "unknown")
        self.assertIsNone(b_rows[-1]["float_a_shares"])
        self.assertTrue(any("share_capital_conflict:b:20250101" == x["key"] for x in anomalies))
        latest = load_latest_share_capital(con, 20250510, allow_gpcw=True)
        self.assertIsNone(latest["b"]["float_a_shares"])
        self.assertEqual(latest["b"]["status"], "unknown")
        # seq disambiguates same-date rows for c
        self.assertEqual(series["c"][-1]["float_a_shares"], 110_000_000)
        self.assertEqual(series["c"][-1]["status"], "known")
        # PIT before announcement: no gpcw visible on 20240429
        early = load_latest_share_capital(con, 20240429, allow_gpcw=True)
        self.assertEqual(early["a"]["float_a_shares"], 150_000_000)
        self.assertNotIn("a", {k for k, v in early.items() if v["source"] == "gpcw"})
        con.close()


class R5P2FeeTests(unittest.TestCase):
    def test_p2_2_fee_decomposition_min_commission_and_rule_dates(self):
        cost = dict(use_fee_rule_table=True, buy_commission_pct=0.05,
                    sell_commission_pct=0.05, slippage_one_way_bps=10.0)
        pre = _cost_components(cost, 20210104)
        self.assertEqual(pre["fee_rule"]["transfer_rule_id"], "TRANSFER_20150801_UNIFIED")
        self.assertAlmostEqual(pre["buy_transfer"], 0.00002)
        self.assertAlmostEqual(pre["stamp"], 0.001)
        post = _cost_components(cost, 20240102)
        self.assertEqual(post["fee_rule"]["transfer_rule_id"], "TRANSFER_20220429_HALF")
        self.assertEqual(post["fee_rule"]["stamp_rule_id"], "STAMP_20230828_HALF")
        self.assertAlmostEqual(post["buy_transfer"], 0.00001)
        self.assertAlmostEqual(post["stamp"], 0.0005)
        self.assertEqual(post["fee_rule"]["rule_status"], "verified")
        # small buy triggers min commission 5 yuan; transfer/stamp independent
        buy = _buy_fill(1000.0, 10.0, cost, 20240102, 5.0)
        self.assertTrue(buy["ok"])
        self.assertAlmostEqual(buy["commission"], 5.0, places=9)
        self.assertAlmostEqual(buy["transfer"], buy["trade_amount"] * 0.00001, places=9)
        self.assertAlmostEqual(buy["stamp"], 0.0, places=12)
        self.assertAlmostEqual(buy["fee_yuan"], 5.0 + buy["transfer"], places=9)
        self.assertAlmostEqual(buy["shares"] * 10.0 + buy["slippage_cost"]
                               + buy["fee_yuan"], 1000.0, places=6)
        # small sell triggers min commission 5 yuan; transfer+stamp added separately
        sell = _sell_fill(100.0, 10.0, cost, 20240102, 5.0)
        self.assertAlmostEqual(sell["commission"], 5.0, places=9)
        self.assertAlmostEqual(sell["stamp"], sell["gross"] * 0.0005, places=9)
        self.assertAlmostEqual(sell["transfer"], sell["gross"] * 0.00001, places=9)
        self.assertAlmostEqual(sell["fee_yuan"],
                               sell["commission"] + sell["transfer"] + sell["stamp"], places=9)
        self.assertAlmostEqual(sell["proceeds"], sell["gross"] - sell["fee_yuan"], places=9)
        pre_sell = _sell_fill(100.0, 10.0, cost, 20210104, 5.0)
        self.assertAlmostEqual(pre_sell["stamp"], pre_sell["gross"] * 0.001, places=9)
        self.assertAlmostEqual(pre_sell["transfer"], pre_sell["gross"] * 0.00002, places=9)
        # total sell fee can never exceed gross proceeds (proceeds >= 0)
        tiny = _sell_fill(1.0, 1.0, cost, 20240102, 5.0)
        self.assertGreaterEqual(tiny["proceeds"], 0.0)
        self.assertLessEqual(tiny["fee_yuan"], tiny["gross"] + 1e-12)
        # portfolio per-trade reconciliation and component totals
        cal = [20240102, 20240103, 20240104, 20240105]
        sd = make_sd("sh600001", cal, [10.0] * 4)
        trades, nav = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                                    cal, cal[0], cal[-1], cost, capacity=1,
                                    holding_days=1, initial_capital=1000.0,
                                    min_commission_yuan=5.0)
        tr = trades[0]
        self.assertAlmostEqual(tr["buy_commission_yuan"], 5.0, places=6)
        self.assertAlmostEqual(tr["sell_commission_yuan"], 5.0, places=6)
        self.assertGreater(tr["buy_transfer_fee_yuan"], 0.0)
        self.assertGreater(tr["sell_transfer_fee_yuan"], 0.0)
        self.assertGreater(tr["sell_stamp_duty_yuan"], 0.0)
        self.assertLess(abs(tr["reconcile_buy_residual"]), 1e-6)
        self.assertLess(abs(tr["reconcile_sell_residual"]), 1e-6)
        agg = aggregate_group(trades, nav, dict(total_return_pct=0.0, daily_returns={}), 1)
        self.assertGreater(agg["cost_buy_commission_total"], 0.0)
        self.assertGreater(agg["cost_sell_stamp_duty_total"], 0.0)
        self.assertEqual(agg["cost_reconcile_residual_max"], 0.0)
        self.assertTrue(all(r["cash"] >= -1e-9 for r in nav))


class R5P2XG4Tests(unittest.TestCase):
    def test_p2_3_price_only_symmetric_zero_fundamentals(self):
        n = 80
        dates = [20200101 + i for i in range(n)]
        closes, opens, vols = xg4_trigger_arrays(n)
        full = make_sd("sh600001", dates, closes, opens=opens, float_shares=5e8,
                       holders=100000.0, f239=1_000_000.0, f264=900_000.0)
        missing = make_sd("sh600002", dates, closes, opens=opens, float_shares=0.0,
                          holders=0.0, f239=0.0, f264=0.0)
        full.volume = vols
        missing.volume = vols
        missing.has_holder[:] = False
        a_full = strategy_arrays(full, compute_indicators(full))
        a_miss = strategy_arrays(missing, compute_indicators(missing))
        for key in ("XG4_price_only_all", "XG4_price_only_active",
                    "XG1_price_only_all", "XG2_price_only_all"):
            np.testing.assert_array_equal(a_full[key], a_miss[key])
        self.assertEqual(int(a_full["XG4_price_only_all"].sum()), 1)
        self.assertEqual(int(a_miss["XG4_price_only_all"].sum()), 1)
        # full XG4 retains TOP_OK and is allowed to differ (asymmetric data is real)
        self.assertNotIn("optimistic", "|".join(a_full.keys()))
        # zero-fundamental dependency is enforced at code and config level
        view = _PriceOnlyView(full)
        for attr in PRICE_ONLY_FORBIDDEN_ATTRS:
            self.assertFalse(hasattr(view, attr), attr)
        import inspect
        from research.backtest import signals as sig_mod
        src = inspect.getsource(sig_mod._price_only_arrays)
        for attr in ("float_shares", "holders", "f239", "f264", "has_holder", "is_st_current"):
            self.assertNotIn(attr, src)
        self.assertTrue(DEFAULT_CONFIG["assertions"]["xg4_price_only_zero_fundamentals"])


class R5RuleVersionTests(unittest.TestCase):
    def test_rule_versions_limits_fees_and_no_current_st_backfill(self):
        sh_pre_cons = limit_policy("SH_MAIN", 20260703, "conservative")
        sh_pre_opt = limit_policy("SH_MAIN", 20260703, "optimistic")
        self.assertAlmostEqual(sh_pre_cons["limit_pct"], 0.05)
        self.assertAlmostEqual(sh_pre_opt["limit_pct"], 0.10)
        self.assertEqual(sh_pre_cons["rule_id"], "SSE_MAIN_RISK_5PCT")
        self.assertEqual(sh_pre_cons["st_status"], "unknown")
        sh_post = limit_policy("SH_MAIN", 20260706, "conservative")
        self.assertAlmostEqual(sh_post["limit_pct"], 0.10)
        self.assertEqual(sh_post["rule_id"], "SSE_MAIN_RISK_10PCT")
        sz_pre = limit_policy("SZ_MAIN", 20260703, "conservative")
        self.assertAlmostEqual(sz_pre["limit_pct"], 0.05)
        self.assertEqual(sz_pre["rule_id"], "SZSE_MAIN_2020_RISK_5PCT")
        self.assertEqual(sz_pre["rule_status"], "known")
        sz_post = limit_policy("SZ_MAIN", 20260706, "optimistic")
        self.assertAlmostEqual(sz_post["limit_pct"], 0.10)
        self.assertEqual(sz_post["rule_id"], "SZSE_MAIN_2026_RISK_10PCT")
        sz_unknown = limit_policy("SZ_MAIN", 20180102, "conservative")
        self.assertEqual(sz_unknown["rule_status"], "unknown")
        self.assertAlmostEqual(sz_unknown["limit_pct"], 0.05)
        self.assertAlmostEqual(limit_policy("SZ_MAIN", 20180102, "optimistic")["limit_pct"], 0.10)
        # dates array matches single-day lookup
        arr_c = limit_pct_array(np.array([20260703, 20260706]), "SH_MAIN", None, "conservative")
        np.testing.assert_allclose(arr_c, [0.05, 0.10])
        # explicit known ST PIT set only (never current names)
        explicit = limit_policy("SH_MAIN", 20200102, "optimistic", known_st_dates=[20200102])
        self.assertAlmostEqual(explicit["limit_pct"], 0.05)
        self.assertEqual(explicit["st_status"], "known_st")
        # explicit known ST uses the dated segment's risk-warning rate, not hard-coded 5%
        arr_st = limit_pct_array(np.array([20200102, 20260706]), "SH_MAIN",
                                 [20200102, 20260706], "optimistic")
        np.testing.assert_allclose(arr_st, [0.05, 0.10])
        arr_cn = limit_pct_array(np.array([20190102, 20210104]), "CHINEXT",
                                 [20190102, 20210104], "optimistic")
        np.testing.assert_allclose(arr_cn, [0.05, 0.20])
        known_post = limit_policy("SH_MAIN", 20260706, "optimistic", known_st_dates=[20260706])
        self.assertAlmostEqual(known_post["limit_pct"], 0.10)
        # fee versions and ex-rights registry
        self.assertEqual(fee_rule(20230827)["stamp_rule_id"], "STAMP_20080919_SELLER_1PERMIL")
        self.assertEqual(fee_rule(20230828)["stamp_rule_id"], "STAMP_20230828_HALF")
        self.assertEqual(fee_rule(20220428)["transfer_rule_id"], "TRANSFER_20150801_UNIFIED")
        self.assertEqual(fee_rule(20220429)["transfer_rule_id"], "TRANSFER_20220429_HALF")
        self.assertEqual(exrights_rule(20240601, "SZSE")["status"], "verified")
        self.assertEqual(exrights_rule(20260706, "SZSE")["rule_id"], "SZSE_EXRIGHTS_2026")
        reg = build_rule_registry()
        self.assertTrue(any("szse.cn" in s["url"] for s in reg["public_sources"]))
        self.assertIn("2026-07-06", reg["limit_segments"]["SH_MAIN"][1]["source"])
        # is_st_current is metadata only: same prices & limit array -> same trades
        cal = [20260101, 20260102, 20260103, 20260104]
        clean = make_sd("sh600001", cal, [10, 10, 10, 10], is_st=False, limit_pct=0.10)
        st_name = make_sd("sh600001", cal, [10, 10, 10, 10], is_st=True, limit_pct=0.10)
        t1, n1 = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": clean},
                               cal, cal[0], cal[-1], COST_GROSS, capacity=1, holding_days=2)
        t2, n2 = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": st_name},
                               cal, cal[0], cal[-1], COST_GROSS, capacity=1, holding_days=2)
        self.assertEqual(t1[0]["net_return_pct"], t2[0]["net_return_pct"])
        self.assertEqual(n1, n2)


class R5RawExecutionTests(unittest.TestCase):
    def _sd_with_ca(self, dates, raw_opens, raw_closes, raw_highs=None, raw_lows=None,
                   events=None):
        dates = np.asarray(dates, dtype=np.int64)
        n = len(dates)
        ro = np.asarray(raw_opens, dtype=np.int64)
        rc = np.asarray(raw_closes, dtype=np.int64)
        rh = np.asarray(raw_highs if raw_highs is not None else np.maximum(ro, rc), dtype=np.int64)
        rl = np.asarray(raw_lows if raw_lows is not None else np.minimum(ro, rc), dtype=np.int64)
        ref = rc.copy()
        scale = np.ones(n)
        ca = {}
        for d, factor, cash in (events or []):
            j = int(np.searchsorted(dates, int(d)))
            if 0 < j < n:
                ca.setdefault(j, []).append((float(factor), float(cash)))
                prev = rc[j - 1] / 100.0
                ref[j] = int(np.floor(((prev - cash) / factor) * 100.0 + 0.5))
                scale[j:] *= float(prev) / (ref[j] / 100.0)
        adj = dict(open_adj=ro * scale, high_adj=rh * scale, low_adj=rl * scale,
                   close_adj=rc * scale, ref_raw=ref)
        raw = np.column_stack([ro, rh, rl, rc])
        fin = dict(holders=np.full(n, 50000.0), f239=np.zeros(n), f264=np.zeros(n),
                   has_holder=np.ones(n, dtype=bool), report_date=np.zeros(n, dtype=int))
        meta = dict(symbol="sh600001", code="600001", name="测试", board="SH_MAIN",
                    active_status="active", is_st_current=False, is_main=True,
                    is_legacy_board=True, is_active=True)
        return StockData(meta, dates, adj, raw, np.full(n, 1e8), np.full(n, 1e6),
                         np.full(n, 5e8), fin, np.full(n, 0.10, dtype=np.float32),
                         scale=scale, ca_events=ca)

    def test_raw_prices_used_for_fills_and_corporate_actions(self):
        cal = [20260101, 20260102, 20260103, 20260104, 20260105]
        # Split 2:1 on d2: raw doubles shares / halves price; scale=2
        sd = self._sd_with_ca(cal, [2000, 2000, 1000, 1100, 1200],
                              [2000, 2000, 1000, 1100, 1200],
                              events=[(20260103, 2.0, 0.0)])
        trades, nav = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                                    cal, cal[0], cal[-1], COST_GROSS, capacity=1,
                                    holding_days=4)
        tr = trades[0]
        # raw entry is 20 yuan, not adjusted 20*2; shares = 1/20 = 0.05
        self.assertAlmostEqual(tr["entry_price_raw"], 20.0, places=6)
        self.assertAlmostEqual(tr["entry_shares"], 0.05, places=6)
        self.assertAlmostEqual(tr["gross_return_pct"], 20.0, places=6)  # raw 12*2=24 adj vs 20
        self.assertAlmostEqual(tr["dividends_yuan"], 0.0)
        self.assertEqual(tr["corporate_action_events"], 1)
        self.assertLess(abs(tr["reconcile_buy_residual"]), 1e-9)
        self.assertLess(abs(tr["reconcile_sell_residual"]), 1e-9)
        # NAV continuous through split (no fake jump/crash)
        self.assertAlmostEqual(nav[1]["nav"], 1.0, places=6)
        self.assertAlmostEqual(nav[2]["nav"], 1.0, places=6)
        # Cash dividend 0.5 yuan/share on d2: gross return includes cash dividend
        cal2 = [20260201, 20260202, 20260203, 20260204]
        sd2 = self._sd_with_ca(cal2, [2000, 2000, 1950, 2000],
                               [2000, 2000, 1950, 2000],
                               events=[(20260203, 1.0, 0.5)])
        trades2, nav2 = run_portfolio([sig(cal2[0], "sh600001")], {"sh600001": sd2},
                                      cal2, cal2[0], cal2[-1], COST_GROSS,
                                      capacity=1, holding_days=3)
        tr2 = trades2[0]
        self.assertGreater(tr2["dividends_yuan"], 0.0)
        self.assertAlmostEqual(tr2["gross_return_pct"], 2.5, places=6)
        self.assertAlmostEqual(nav2[2]["nav"], 1.0, places=4)  # ex-date value + cash dividend
        self.assertAlmostEqual(nav2[3]["nav"], 1.025, places=4)
        # rights issue participation when cash is sufficient (capacity=2 leaves cash)
        cal3 = [20260301, 20260302, 20260303, 20260304]
        sd3 = self._sd_with_ca(cal3, [2000, 2000, 1525, 1600],
                               [2000, 2000, 1525, 1600],
                               events=[(20260303, 1.4, -1.344)])
        trades3, nav3 = run_portfolio([sig(cal3[0], "sh600001")], {"sh600001": sd3},
                                      cal3, cal3[0], cal3[-1], COST_GROSS,
                                      capacity=2, holding_days=2, initial_capital=1000.0)
        tr3 = trades3[0]
        self.assertGreater(tr3["rights_paid_yuan"], 0.0)
        self.assertFalse(tr3["rights_skipped"])
        self.assertGreater(tr3["exit_shares"] if "exit_shares" in tr3 else tr3["entry_shares"], 0.0)
        self.assertTrue(all(r["cash"] >= -1e-9 for r in nav3))


class R5InsufficientAndRegistryTests(unittest.TestCase):
    def test_insufficient_sample_suppression_and_experiment_registry(self):
        cal = [20260101, 20260102, 20260103, 20260104, 20260105]
        sd = make_sd("sh600001", cal, [10, 10, 11, 12, 12])
        trades, nav = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                                    cal, cal[0], cal[-1], COST_GROSS, capacity=1, holding_days=4)
        bench = dict(daily_returns={d: 0.0 for d in cal}, total_return_pct=0.0,
                     maxdd_pct=0.0, rule="fixture")
        sup = aggregate_group(trades, nav, bench, 1, enforce_insufficient=True)
        self.assertTrue(sup["insufficient_sample"])
        self.assertEqual(sup["statistical_inference"], "insufficient_sample")
        self.assertIn("insufficient_sample", sup["statistical_note"])
        for key in ("bootstrap_nav_cum_ci_low", "bootstrap_nav_cum_ci_high",
                    "bootstrap_nav_mean_daily_ci_low", "bootstrap_daily_eq_cum_ci_low"):
            self.assertIsNone(sup[key], key)
        self.assertIsNotNone(sup["nav_total_return_pct"])
        legacy = aggregate_group(trades, nav, bench, 1, enforce_insufficient=False)
        self.assertTrue(legacy["insufficient_sample"])
        self.assertIsNotNone(legacy["bootstrap_nav_cum_ci_low"])
        reg = experiment_registry(DEFAULT_CONFIG)
        self.assertEqual(reg["registry_version"], "r6-2026-12-28")
        self.assertEqual(reg["variant_count"], 25)
        self.assertTrue(all("optimistic" not in v["variant_key"] for v in reg["variants"]))
        self.assertEqual(reg["blind_sample_labels"]["test_2024_2026"], "viewed_non_blind")
        self.assertIn("post_20261228_future", reg["blind_sample_labels"])
        ids = {a["id"] for a in reg["attempts"]}
        self.assertIn("PARAM-GRID-SEARCH", ids)
        self.assertIn("R4-INTERRUPTED", ids)
        self.assertIn("R6-P0-P1-REMEDIATION", ids)


class R5WalkForwardTests(unittest.TestCase):
    def test_single_nonredundant_purged_folds_and_true_expanding_rows(self):
        cal = list(range(20200101, 20200101 + 300))
        cfg = dict(DEFAULT_CONFIG)
        cfg["asof"] = 20201231
        cfg["start_date"] = 20200101
        cfg["holding_days"] = 5
        cfg["purge_days"] = 5
        cfg["max_defer_days"] = 10
        cfg["walk_forward"] = dict(DEFAULT_CONFIG["walk_forward"])
        cfg["walk_forward"].update(dict(train_days=60, valid_days=20, test_days=20,
                                       step_days=20, max_folds_per_mode=None,
                                       variants=["XG4_legacy"], cost_scenario="gross"))
        folds = build_walk_forward_folds(cal, cfg)
        self.assertGreater(len(folds), 4)  # no max_folds_per_mode=4 truncation
        horizon = 15  # max(5, 5, 5+10)
        for f in folds:
            self.assertEqual(f["mode"], "purged_walk_forward")
            self.assertEqual(f["purge_horizon_days"], horizon)
            self.assertEqual(f["purge_gap"], horizon)
            self.assertGreater(f["valid_start"], f["train_end"])
            self.assertLess(f["valid_end"], f["test_start"])
            self.assertEqual(f["train_rows_rolling"], 60)
            self.assertEqual(f["valid_rows"], 20)
            self.assertLessEqual(f["test_rows"], 20)
            self.assertEqual(f["test_days_planned"], 20)
            self.assertEqual(
                f["train_rows_expanding"],
                f["train_end_expanding"] - f["train_start_expanding"] + 1)
            self.assertEqual(f["train_start_expanding"], f["train_start"])
        self.assertEqual(len({(f["test_start"], f["test_end"]) for f in folds}), len(folds))
        self.assertEqual(len({f["test_start"] for f in folds}), len(folds))
        expanding_rows = [f["train_rows_expanding"] for f in folds]
        self.assertEqual(expanding_rows[0], 60)
        self.assertEqual(expanding_rows, sorted(expanding_rows))
        self.assertGreater(expanding_rows[-1], 60)
        self.assertLessEqual(folds[-1]["test_end"], cal[-1])
        # purge tail: signal near fold end must be dropped
        days = [f["test_start"] + i for i in range(20)]
        recs = [{"signal_date": f["test_start"], "symbol": "sh600001"} for f in folds[:1]]
        recs += [{"signal_date": days[-1], "symbol": "sh600001"}]
        out, info = filter_window_signals(recs, "custom", days[0], days[-1], days,
                                          holding_days=5, purge_days=5, embargo_days=0,
                                          max_defer_days=10)
        self.assertEqual(info["purge_horizon"], 15)
        self.assertEqual(len(out), 1)

    def test_walk_forward_evaluation_records_intervals_and_counts(self):
        cal = list(range(20200101, 20200101 + 260))
        cfg = dict(DEFAULT_CONFIG)
        cfg["asof"] = cal[-1]
        cfg["start_date"] = cal[0]
        cfg["holding_days"] = 3
        cfg["purge_days"] = 3
        cfg["max_defer_days"] = 2
        cfg["default_capacity"] = 1
        cfg["cost_scenarios"] = {"gross": DEFAULT_CONFIG["cost_scenarios"]["gross"]}
        cfg["windows"] = {"full_2016_2026": [cal[0], cal[-1]]}
        cfg["walk_forward"] = dict(enabled=True, modes=["rolling"], train_days=60,
                                   valid_days=15, test_days=15, step_days=15,
                                   max_folds_per_mode=1, variants=["T"],
                                   cost_scenario="gross", capacity=1)
        sd = make_sd("sh600001", cal, [10.0] * len(cal))
        folds = build_walk_forward_folds(cal, cfg)
        self.assertGreaterEqual(len(folds), 6)
        f = folds[0]
        sigs = [dict(strategy="T", scope="mainboard", variant="baseline", variant_key="T",
                     kind="test", signal_date=d, symbol="sh600001", is_active=True,
                     is_st_current=False, has_holder=True, board="SH_MAIN",
                     field_stratum="field_complete_verified")
                for d in cal]
        scan = dict(signals=sigs, stock_map={"sh600001": sd.to_exec()}, calendar=cal,
                    index_close={d: 100.0 + i * 0.1 for i, d in enumerate(cal)},
                    index_bars={}, coverage={})
        rows, fold_rows = evaluate_walk_forward(scan, cfg)
        self.assertEqual(len(fold_rows), len(folds))
        self.assertEqual(len(rows), len(folds))  # one row per fold, no rolling/expanding duplicate
        self.assertGreater(fold_rows[0]["train_signal_rows_all_variants"], 0)
        self.assertGreater(fold_rows[0]["valid_signal_rows_all_variants"], 0)
        self.assertGreater(fold_rows[0]["test_signal_rows_raw_all_variants"], 0)
        r = rows[0]
        self.assertIn("train_rows_rolling", r)
        self.assertIn("train_rows_expanding", r)
        self.assertIn("valid_rows", r)
        self.assertIn("test_rows", r)
        self.assertGreaterEqual(r["test_purged_tail_signals"], 1)
        self.assertTrue(r["evaluated"])
        self.assertEqual(r["mode"], "purged_walk_forward")


class R5StrategyAndDescriptionTests(unittest.TestCase):
    def test_strategy_matrix_parity_and_frozen_hashes(self):
        res = run_strategy_matrix({})
        by = {x["key"]: x for x in res["strategies"]}
        self.assertEqual(set(by), {"XG1", "XG2", "XG3", "XG4"})
        for key, item in by.items():
            self.assertTrue(item["required_tokens_all_present"], key)
            self.assertIn("未验收", item["tdx_client_compile"])
            self.assertEqual(len(item["sha256"]), 64)
        for key in ("XG1", "XG2", "XG4"):
            p = by[key]["tdx_python_price_core_parity"]
            self.assertTrue(p["ok"], (key, p))
            self.assertGreater(p["tdx_count"], 0, key)
            self.assertEqual(p["tdx_count"], p["python_count"], key)
            ev = by[key]["event_panel_tdx_python_price_core_parity"]
            self.assertTrue(ev["ok"], (key, ev))
            self.assertTrue(ev["has_exrights_event"])
            self.assertEqual(ev["event_factor"], 2.0)
        floor = res["price_floor_basis_difference"]
        self.assertGreater(floor["differing_bars"], 0)
        self.assertEqual(floor["raw_close_ge3_bars"], floor["adjusted_close_ge3_bars"] - floor["differing_bars"])
        self.assertTrue(by["XG3"]["tdx_python_price_core_parity"]["skipped"])
        self.assertIn("insufficient", by["XG3"]["pit_limits"][0])

    def test_p2_4_governance_description_consistency(self):
        cfg = load_config()
        self.assertEqual(cfg["research_version"], "v2.5.0-R6")
        self.assertIn("HOLD", cfg["status"])
        self.assertEqual(cfg["delisting_recovery_rate"], 1.0)
        self.assertEqual(cfg["delisting_recovery_rates"], [1.0, 0.5, 0.0])
        self.assertIn("research/backtest/fixtures/xg3_20261218", cfg["xg3_fixed_sample"]["relative_csv"])
        self.assertNotIn("optimistic_nonst_ref", json.dumps(cfg, ensure_ascii=False))
        self.assertNotIn("R3/R4主基线为无2026现名ST回填", cfg["scope_definitions"]["mainboard"])
        self.assertIn("unknown", cfg["scope_definitions"]["mainboard"])
        self.assertEqual(cfg["assertions"]["no_current_st_historical_filter"], True)
        self.assertEqual(cfg["assertions"]["xg4_price_only_zero_fundamentals"], True)
        reg = build_rule_registry()
        self.assertEqual(reg["status"], "Research Only / HOLD")
        self.assertIn("unknown", reg["policy"])
        self.assertTrue(any(x["rule_id"] == "SSE_MAIN_RISK_10PCT" for x in reg["limit_segments"]["SH_MAIN"]))
        self.assertTrue(any("szse.cn" in s["url"] for s in reg["public_sources"]))
        self.assertIn("未验收", json.dumps({"tdx": "通达信客户端编译：未验收"}, ensure_ascii=False))
        # config narrowing override must still replace collection mappings
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "c.json"
            p.write_text('{"windows":{"last_500d":[20241205,20261225]}}', encoding="utf-8")
            c2 = load_config(p)
        self.assertEqual(list(c2["windows"].keys()), ["last_500d"])
        self.assertEqual(c2["research_version"], "v2.5.0-R6")


class R5CliErrorAndTruncationTests(unittest.TestCase):
    def test_err_config_db_freeze_and_readonly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            asof = 20261231
            db = root / "s.db"
            build_db(db, asof, 20261229)
            pre = sha(db)
            # 1) invalid window -> exit 2, structured error, no out dir
            cfg = make_config(asof)
            cfg["windows"] = {"bad": [20261231, 20260101]}
            cp = root / "bad.json"
            cp.write_text(json.dumps(cfg), encoding="utf-8")
            out = root / "out_bad"
            r = _run_cli(["--db", db, "--asof", asof, "--config", cp, "--out", out, "--skip-xg3"])
            self.assertEqual(r.returncode, 2, r.stderr)
            err = json.loads(r.stderr.strip().splitlines()[-1])
            self.assertEqual(err["error_code"], "CONFIG_INVALID_WINDOW")
            self.assertFalse(out.exists())
            # 2) corrupt / unreadable DB -> exit 3, no out dir, no DB write
            bad_db = root / "corrupt.db"
            bad_db.write_text("not a sqlite database", encoding="utf-8")
            bid = sha(bad_db)
            cp_ok = root / "ok.json"
            cp_ok.write_text(json.dumps(make_config(asof)), encoding="utf-8")
            out2 = root / "out_db"
            r2 = _run_cli(["--db", bad_db, "--asof", asof, "--config", cp_ok,
                           "--out", out2, "--skip-xg3"])
            self.assertEqual(r2.returncode, 3, r2.stderr)
            self.assertEqual(json.loads(r2.stderr.strip().splitlines()[-1])["error_code"],
                             "DB_READONLY_OPEN_FAILED")
            self.assertFalse(out2.exists())
            self.assertEqual(sha(bad_db), bid)
            # 3) frozen hash mismatch -> exit 4, no out dir
            target = root / "frozen.txt"
            target.write_text("frozen", encoding="utf-8")
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({"base": str(root), "files": [
                {"path": "frozen.txt", "sha256": "0" * 64}]}), encoding="utf-8")
            out3 = root / "out_freeze"
            r3 = _run_cli(["--db", db, "--asof", asof, "--config", cp_ok,
                           "--out", out3, "--skip-xg3", "--freeze-manifest", manifest])
            self.assertEqual(r3.returncode, 4, r3.stderr)
            self.assertEqual(json.loads(r3.stderr.strip().splitlines()[-1])["error_code"],
                             "FROZEN_HASH_MISMATCH")
            self.assertFalse(out3.exists())
            # 4) connect_ro query_only blocks writes and leaves DB bytes intact
            con = connect_ro(db)
            self.assertEqual(con.execute("PRAGMA query_only").fetchone()[0], 1)
            with self.assertRaises(sqlite3.OperationalError):
                con.execute("CREATE TABLE should_fail(x INTEGER)")
            con.close()
            self.assertEqual(sha(db), pre)
            # 5) matching manifest passes and records check
            good = root / "good.json"
            good.write_text(json.dumps({"base": str(root), "files": [
                {"path": "frozen.txt", "sha256": sha(target)}]}), encoding="utf-8")
            out4 = root / "out_good"
            r4 = _run_cli(["--db", db, "--asof", asof, "--config", cp_ok,
                           "--out", out4, "--skip-xg3", "--freeze-manifest", good])
            self.assertEqual(r4.returncode, 0, r4.stderr + r4.stdout)
            meta = json.loads((out4 / "run_meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["freeze_manifest"]["count"], 1)
            self.assertEqual(sha(db), pre)

    def test_prefix_truncation_full_vs_physical_cut(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            full_asof, cut = 20261231, 20261230
            full_db = root / "full.db"
            build_db(full_db, full_asof, 20261229)
            cut_db = root / "cut.db"
            con = sqlite3.connect(cut_db)
            src = sqlite3.connect(full_db)
            for table in ("trading_calendar", "daily_prices", "adjust_events", "stocks",
                          "share_capital", "financials", "index_daily"):
                cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
                ddl = src.execute("SELECT sql FROM sqlite_master WHERE name=?", (table,)).fetchone()[0]
                con.execute(ddl)
                if "date" in cols:
                    rows = src.execute(f"SELECT * FROM {table} WHERE date<=?", (cut,)).fetchall()
                else:
                    rows = src.execute(f"SELECT * FROM {table}").fetchall()
                con.executemany(f"INSERT INTO {table} VALUES({','.join('?' * len(cols))})", rows)
            src.close()
            con.commit()
            con.close()
            traces = {}
            for label, db, asof in (("full", full_db, full_asof), ("cut", cut_db, cut)):
                cfg = make_config(asof)
                cfg["max_defer_days"] = 2
                cfg["walk_forward"] = {"enabled": False}
                cp = root / f"{label}.json"
                cp.write_text(json.dumps(cfg), encoding="utf-8")
                out = root / f"out_{label}"
                tr = root / f"trace_{label}.json"
                r = _run_cli(["--db", db, "--asof", asof, "--config", cp,
                              "--out", out, "--skip-xg3", "--trace-out", tr])
                self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
                traces[label] = json.loads(tr.read_text(encoding="utf-8"))
            full, trunc = traces["full"], traces["cut"]
            fs = [x for x in full["signal_records"] if x["signal_date"] <= cut]
            ts = [x for x in trunc["signal_records"]]
            self.assertEqual(fs, ts)
            self.assertGreater(len(fs), 0)
            common_nav = set(full["nav_by_key"]) & set(trunc["nav_by_key"])
            self.assertTrue(common_nav)
            for key in sorted(common_nav):
                a = [dict(r) for r in full["nav_by_key"][key] if r["date"] <= cut]
                b = [dict(r) for r in trunc["nav_by_key"][key]]
                self.assertEqual(a, b, key)
            # trade projection: entries <= cut and exits <= cut must match exactly
            def key_of(t):
                return (t["variant_key"], t["window"], t["signal_date"],
                        t["symbol_hash"], t["strategy"], t["scope"])
            full_map = {key_of(t): t for t in full["trades"]}
            for t in trunc["trades"]:
                k = key_of(t)
                self.assertIn(k, full_map, k)
                f = full_map[k]
                for fld in ("entry_date", "entry_shares", "entry_price_raw",
                            "slot_budget", "buy_commission_yuan", "buy_fee_yuan"):
                    self.assertEqual(t.get(fld), f.get(fld), (k, fld))
                if t.get("exit_date") is not None and int(t["exit_date"]) <= cut:
                    for fld in ("exit_date", "status", "net_return_pct", "sell_fee_yuan",
                                "sell_stamp_duty_yuan"):
                        self.assertEqual(t.get(fld), f.get(fld), (k, fld))
                else:
                    self.assertTrue(f.get("exit_date") is None or int(f["exit_date"]) > cut, k)


if __name__ == "__main__":
    unittest.main()
