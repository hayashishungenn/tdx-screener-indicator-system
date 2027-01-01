"""R6 regression suite: P0/P1 remediation, lot sizing, statistics and governance."""
import copy
import json
import math
import sqlite3
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import numpy as np

_ROOT = Path(__file__).resolve().parents[2]
_HERE = Path(__file__).resolve().parent
for _p in (_ROOT, _HERE, _ROOT / "research", _ROOT / "research" / "weekly",
           _ROOT / "research" / "weekly" / "screen" / "mainboard", _ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from test_r3_fixes import COST_BASE, COST_GROSS, make_sd, sig  # noqa: E402
from research.backtest.config import DEFAULT_CONFIG  # noqa: E402
from research.backtest.data import StockData, load_stock_data  # noqa: E402
from research.backtest.diagnostics import (  # noqa: E402
    accumulate_filter_funnel, evaluate_xg3_fixed, load_xg3_sample,
    multiple_testing_summary, xg3_trade_breakdown)
from research.backtest.metrics import (  # noqa: E402
    aggregate_group, annualized_sharpe, deflated_sharpe_ratio,
    holm_bonferroni, multiple_testing_rows, optimal_block_length)
from research.backtest.portfolio import (_buy_fill, _sell_fill,  # noqa: E402
                                         run_portfolio)
from research.backtest.runner import (  # noqa: E402
    _attach_survivorship_peers, build_walk_forward_folds)
from research.backtest.signals import VARIANT_META  # noqa: E402
from research.backtest.walkforward import annual_performance  # noqa: E402
import simulate as mainboard_simulate  # noqa: E402


def _weekdays_between(start, end):
    cur = date(int(str(start)[:4]), int(str(start)[4:6]), int(str(start)[6:8]))
    stop = date(int(str(end)[:4]), int(str(end)[4:6]), int(str(end)[6:8]))
    out = []
    while cur <= stop:
        if cur.weekday() < 5:
            out.append(int(cur.strftime("%Y%m%d")))
        cur += timedelta(days=1)
    return out


class R6ProbeABTests(unittest.TestCase):
    def test_probe_a_slippage_clamped_to_legal_limit_up_and_down(self):
        cost = {"use_fee_rule_table": True, "buy_commission_pct": 0.05,
                "sell_commission_pct": 0.05, "slippage_one_way_bps": 20.0}
        cal = [20260101, 20260102, 20260103]
        sd = make_sd("sh600001", cal, [10.0, 10.99, 9.01],
                     opens=[10.0, 10.99, 9.01],
                     raw_opens=[1000, 1099, 901], raw_closes=[1000, 1099, 901],
                     raw_lows=[1000, 1098, 901], refs=[1000, 1000, 1000])
        trades, nav = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                                    cal, cal[0], cal[-1], cost, capacity=1, holding_days=2)
        tr = trades[0]
        # pre-close 10.00 -> legal limit-up 11.00; 10.99*1.002=11.01198 is clamped
        self.assertAlmostEqual(tr["entry_price_raw"], 10.99, places=6)
        self.assertAlmostEqual(tr["entry_exec_price_raw"], 11.00, places=6)
        self.assertTrue(tr["buy_slippage_clamped"])
        # exit base 9.01*0.998=8.99198 < limit-down 9.00 -> clamped up to 9.00
        self.assertAlmostEqual(tr["exit_price_raw"], 9.01, places=6)
        self.assertAlmostEqual(tr["exit_exec_price_raw"], 9.00, places=6)
        self.assertTrue(tr["sell_slippage_clamped"])
        self.assertLess(abs(tr["reconcile_buy_residual"]), 1e-10)
        self.assertLess(abs(tr["reconcile_sell_residual"]), 1e-10)
        self.assertAlmostEqual(tr["buy_slippage_yuan"],
                               tr["entry_shares"] * (11.00 - 10.99), places=12)
        self.assertAlmostEqual(tr["sell_slippage_yuan"],
                               tr["exit_shares"] * (9.01 - 9.00), places=12)
        self.assertTrue(all(r["cash"] >= -1e-12 for r in nav))
        # direct fill helpers
        buy = _buy_fill(1000.0, 10.99, cost, 20260102, None, limit_up_yuan=11.00)
        self.assertAlmostEqual(buy["exec_price"], 11.00, places=9)
        self.assertTrue(buy["slippage_clamped_to_limit"])
        sell = _sell_fill(100.0, 9.01, cost, 20260103, None, limit_down_yuan=9.00)
        self.assertAlmostEqual(sell["exec_price"], 9.00, places=9)
        self.assertTrue(sell["slippage_clamped_to_limit"])
        self.assertAlmostEqual(sell["proceeds"],
                               sell["gross"] - sell["fee_yuan"], places=9)

    def test_unlimited_session_or_delisting_below_nominal_limit_not_inflated(self):
        # Delisting-consolidation or unlimited-session bar closing at -20% (8.00 vs ref 10.00):
        # _sell_fill must never clamp 8.00 upward to nominal 9.00 limit_down.
        fill = _sell_fill(
            shares=1000.0, raw_exit_base_yuan=8.00,
            cost={"sell_commission_pct": 0.0, "slippage_one_way_bps": 10.0},
            day=20260104, min_commission_yuan=None, limit_down_yuan=9.00,
        )
        self.assertLessEqual(fill["exec_price"], 8.00)
        self.assertAlmostEqual(fill["exec_price"], 8.00 * 0.999, places=6)
        self.assertFalse(fill["slippage_clamped_to_limit"])

    def test_probe_b_take_profit_blocked_on_sealed_limit_down(self):
        cal = [20260101, 20260102, 20260103, 20260104]
        sd = make_sd("sh600001", cal, [10.0, 11.0, 9.90, 10.00],
                     opens=[10.0, 9.00, 9.90, 10.00],
                     raw_opens=[1000, 900, 990, 1000],
                     raw_closes=[1000, 1100, 990, 1000],
                     raw_lows=[1000, 900, 990, 990],
                     refs=[1000, 1000, 1100, 990])
        trades, _ = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                                  cal, cal[0], cal[-1], COST_BASE, capacity=1,
                                  holding_days=2, take_profit_pct=10.0)
        tr = trades[0]
        # day2 sealed limit-down (O=H=L=C=9.90 <= limit_down 9.90) must not
        # trigger take-profit at 9.00*1.10 = 9.90; exit deferred to day3.
        self.assertEqual(tr["status"], "顺延")
        self.assertNotEqual(tr["exit_date"], cal[2])
        self.assertEqual(tr["exit_date"], cal[3])
        self.assertGreaterEqual(tr["defer_limit_down"], 1)
        self.assertAlmostEqual(tr["exit_price_raw"], 10.00, places=6)
        # simulate.outcome: sealed day2 skipped, day3 high below target -> expiry
        bars = {
            cal[0]: (1000.0, 1100.0, 1100.0, 1000, 1100, 900, 1000, 900.0),
            cal[1]: (900.0, 900.0, 900.0, 900, 900, 900, 1000, 900.0),
            cal[2]: (990.0, 990.0, 990.0, 990, 990, 990, 1100, 990.0),
            cal[3]: (950.0, 960.0, 950.0, 950, 950, 940, 990, 940.0),
        }
        state, day, _ = mainboard_simulate.outcome(bars, cal[:3], 10, cost=0.0)
        self.assertNotEqual(state, "止盈")
        self.assertEqual((state, day), ("待退出", ""))
        state2, day2, _ = mainboard_simulate.outcome(bars, cal, 10, cost=0.0)
        self.assertEqual((state2, day2), ("顺延", cal[3]))

    def test_probe_b_simulate_expiry_slippage_clamped_and_tp_base_in_range(self):
        cal = [20260101, 20260102, 20260103]
        bars = {
            cal[0]: (1000.0, 1000.0, 1000.0, 1000, 1000, 1000, 1000, 1000.0),
            cal[1]: (1000.0, 1010.0, 1005.0, 1000, 1005, 995, 1000, 995.0),
            cal[2]: (901.0, 901.0, 901.0, 901, 901, 901, 1000, 901.0),
        }
        state, day, net = mainboard_simulate.outcome(bars, cal, 0, cost=0.0,
                                                    slippage=0.01)
        self.assertEqual((state, day), ("到期", cal[2]))
        entry = 1000.0 * 1.01
        sell = max(901.0 * 0.99, 900.0)  # limit-down 900.0 clamps slipped exit
        self.assertAlmostEqual(net, (sell / entry - 1) * 100, places=6)
        # take-profit base clamped inside [low, high] even with odd open
        bars_tp = {
            cal[0]: (1000.0, 1000.0, 1000.0, 1000, 1000, 1000, 1000, 1000.0),
            cal[1]: (1200.0, 1200.0, 1150.0, 1200, 1150, 1100, 1000, 1100.0),
        }
        state_tp, _, _ = mainboard_simulate.outcome(bars_tp, cal[:2], 10, cost=0.0)
        self.assertEqual(state_tp, "止盈")


class R6ProbeCTests(unittest.TestCase):
    def test_probe_c_rights_skip_never_blocks_dividend_or_split(self):
        cal = [20260101 + i for i in range(6)]
        sd = make_sd("sh600001", cal,
                     [10.0, 10.0, 9.0, 5.0, 5.0, 5.0],
                     opens=[10.0, 10.0, 9.0, 5.0, 5.0, 5.0],
                     raw_opens=[1000, 1000, 900, 500, 500, 500],
                     raw_closes=[1000, 1000, 900, 500, 500, 500],
                     raw_lows=[995, 995, 895, 495, 495, 495],
                     refs=[1000, 1000, 900, 500, 500, 500])
        # day2: rights 1.4x at -1.344/share (cash 0 -> skipped) + same-day
        # cash dividend 10.0/share; day3: 2-for-1 share split; day4: later
        # dividend 1.0/share.  A skipped rights event must not block any of them.
        sd.ca_events = {2: [(1.4, -1.344), (1.0, 10.0)], 3: [(2.0, 0.0)],
                        4: [(1.0, 1.0)]}
        trades, nav = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                                    cal, cal[0], cal[-1], COST_GROSS, capacity=1,
                                    holding_days=5, initial_capital=1000.0)
        tr = trades[0]
        self.assertTrue(tr["rights_skipped"])
        self.assertEqual(tr["rights_skipped_count"], 1)
        # 100 shares * 10 yuan same-day = 1000; after split 200 shares * 1 = 200
        self.assertAlmostEqual(tr["dividends_yuan"], 1200.0, places=6)
        self.assertEqual(tr["corporate_action_events"], 3)
        self.assertAlmostEqual(tr["exit_shares"], 200.0, places=6)
        self.assertAlmostEqual(tr["gross_return_pct"], 120.0, places=6)
        self.assertAlmostEqual(tr["net_return_pct"], 120.0, places=6)
        self.assertTrue(all(r["cash"] >= -1e-9 for r in nav))


class R6ProbeDTests(unittest.TestCase):
    def test_probe_d_delisting_settlement_date_and_recovery_sensitivity(self):
        cal = [20240102, 20240103, 20240104, 20240105, 20240108, 20240109]
        sd = make_sd("sh600001", cal[:3], [10.0, 10.0, 8.0],
                     opens=[10.0, 10.0, 8.0],
                     raw_opens=[1000, 1000, 800], raw_closes=[1000, 1000, 800],
                     raw_lows=[1000, 1000, 800],
                     refs=[1000, 1000, 800], status="delisted")
        expected = {1.0: -20.0, 0.5: -60.0, 0.0: -100.0}
        for rate, exp_ret in expected.items():
            trades, nav = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                                        cal, cal[0], cal[-1], COST_GROSS, capacity=1,
                                        holding_days=3, delisting_recovery_rate=rate)
            tr = trades[0]
            self.assertEqual(tr["status"], "退市强平")
            # cash/NAV settlement happens on d=20240105, not last trade 0104
            self.assertEqual(tr["exit_date"], 20240105)
            self.assertEqual(tr["last_trade_date"], 20240104)
            self.assertEqual(tr["exit_price_date"], 20240104)
            self.assertAlmostEqual(tr["delisting_recovery_rate"], rate, places=9)
            self.assertAlmostEqual(tr["net_return_pct"], exp_ret, places=4)
            self.assertLess(abs(tr["reconcile_sell_residual"]), 1e-12)
            by_date = {r["date"]: r for r in nav}
            self.assertAlmostEqual(by_date[20240104]["position_value"], 0.8, places=6)
            self.assertAlmostEqual(by_date[20240105]["cash"], 0.8 * rate, places=6)
            self.assertAlmostEqual(by_date[20240105]["nav"], 0.8 * rate, places=6)
        with self.assertRaises(ValueError):
            run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                          cal, cal[0], cal[-1], COST_GROSS, capacity=1,
                          holding_days=3, delisting_recovery_rate=1.5)
        # A normal exit processed before the delisting exit must not reset the
        # configured recovery rate (regression for loop-variable shadowing).
        cal2 = [20240102, 20240103, 20240104, 20240105, 20240108, 20240109]
        sd_ok = make_sd("sh600002", cal2[:4], [10.0, 10.0, 10.0, 10.0])
        sd_del = make_sd("sh600003", cal2[:3], [10.0, 10.0, 8.0],
                         opens=[10.0, 10.0, 8.0],
                         raw_opens=[1000, 1000, 800], raw_closes=[1000, 1000, 800],
                         raw_lows=[1000, 1000, 800], refs=[1000, 1000, 800],
                         status="delisted")
        trades_mix, _ = run_portfolio(
            [sig(cal2[0], "sh600002", priority=0), sig(cal2[0], "sh600003", priority=1)],
            {"sh600002": sd_ok, "sh600003": sd_del}, cal2, cal2[0], cal2[-1],
            COST_GROSS, capacity=2, holding_days=3, delisting_recovery_rate=0.5)
        by_sym = {t["symbol"]: t for t in trades_mix}
        self.assertEqual(by_sym["sh600002"]["status"], "到期")
        self.assertEqual(by_sym["sh600003"]["status"], "退市强平")
        self.assertAlmostEqual(by_sym["sh600003"]["net_return_pct"], -60.0, places=4)


class RecoveryPropagationTests(unittest.TestCase):
    def case(self, rate):
        cal = [20240102, 20240103, 20240104, 20240105, 20240108, 20240109]
        sd = make_sd("sh600001", cal[:3], [10.0, 10.0, 8.0],
                     raw_opens=[1000, 1000, 800], raw_closes=[1000, 1000, 800],
                     raw_lows=[1000, 1000, 800], refs=[1000, 1000, 800],
                     status="delisted")
        rec = dict(sig(cal[0], "sh600001"), strategy="XG1", variant_key="XG1_main")
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg.update(asof=cal[-1], start_date=cal[0], holding_days=3, purge_days=0,
                   embargo_days=0, max_defer_days=0, default_capacity=1,
                   capacities=[1], delisting_recovery_rate=rate,
                   windows={"full_2016_2026": [cal[0], cal[-1]]},
                   cost_scenarios={"baseline": dict(COST_GROSS)},
                   bootstrap={"resamples": 5, "block_length": 1, "seed": 7})
        cfg["walk_forward"] = dict(enabled=True, variants=["XG1_main"],
                                   capacity=1, cost_scenario="baseline")
        cov = dict(historical_st_coverage=0.0, historical_margin_coverage=0.0,
                   historical_margin_note="unknown", historical_free_float_coverage=0.0,
                   gbbq_lagging_share=0.0)
        scan = dict(signals=[rec], stock_map={"sh600001": sd.to_exec()}, calendar=cal,
                    index_close={d: 100.0 for d in cal}, coverage=cov, index_bars={})
        return scan, cfg

    def test_boundary_wrapper_matches_complete_direct_execution(self):
        from research.backtest.config import portfolio_settings
        from research.backtest.walkforward import simulate_with_boundary_purge
        for rate, expected in ((1.0, -20.0), (0.5, -60.0), (0.0, -100.0)):
            for purge in (False, True):
                with self.subTest(rate=rate, purge=purge):
                    scan, cfg = self.case(rate)
                    direct = run_portfolio(scan["signals"], scan["stock_map"],
                        scan["calendar"], cfg["start_date"], cfg["asof"], COST_GROSS,
                        capacity=1, holding_days=3, delisting_recovery_rate=rate,
                        **portfolio_settings(cfg))
                    result = simulate_with_boundary_purge(scan["signals"], scan["stock_map"],
                        scan["calendar"], cfg["start_date"], cfg["asof"], COST_GROSS,
                        3, 1, portfolio_settings(cfg), purge, delisting_recovery_rate=rate)
                    self.assertAlmostEqual(result["trades"][0]["net_return_pct"], expected)
                    # The wrapper adds a diagnostic horizon to completed trades only.
                    for trade in result["trades"]:
                        trade.pop("actual_exit_horizon", None)
                    self.assertEqual(result["trades"], direct[0])
                    self.assertEqual(result["nav"], direct[1])

    def test_summary_regimes_capacity_and_limit_layers_use_configured_recovery(self):
        from research.backtest.runner import evaluate_all, limit_policy_sensitivity
        for rate, expected in ((1.0, -20.0), (0.5, -60.0), (0.0, -100.0)):
            with self.subTest(rate=rate):
                scan, cfg = self.case(rate)
                rows, capacity, _ = evaluate_all(scan, cfg, progress=False)
                layers, _ = limit_policy_sensitivity(scan, cfg)
                self.assertTrue(rows)
                self.assertTrue(capacity)
                self.assertTrue(layers)
                for row in rows + capacity + layers:
                    self.assertAlmostEqual(row["net_mean_pct"], expected, places=4)
                    self.assertAlmostEqual(row["delisting_recovery_rate"], rate)

    def test_annual_uncached_walkforward_and_trace_use_configured_recovery(self):
        from research.backtest.walkforward import evaluate_walk_forward
        from research_cli import build_trace
        fold = dict(fold_id="test", mode="purged_walk_forward", fold_index=0,
                    train_start_rolling=20230101, train_end_rolling=20231201,
                    train_rows_rolling=10, train_start_expanding=20230101,
                    train_end_expanding=20231201, train_rows_expanding=10,
                    train_start=20230101, train_end=20231201, train_rows=10,
                    valid_start=20231204, valid_end=20231229, valid_rows=10,
                    test_start=20240102, test_end=20240109, test_rows=6,
                    test_days_planned=6, partial_final_fold=False,
                    purge_horizon_days=3, purge_gap=3)
        for rate, expected in ((1.0, -20.0), (0.5, -60.0), (0.0, -100.0)):
            with self.subTest(rate=rate):
                scan, cfg = self.case(rate)
                annual = annual_performance(scan, cfg)
                self.assertAlmostEqual(annual[0]["net_mean_pct"], expected, places=4)
                self.assertAlmostEqual(annual[0]["delisting_recovery_rate"], rate)
                with patch("research.backtest.walkforward.build_walk_forward_folds", return_value=[fold]):
                    rows, _ = evaluate_walk_forward(scan, cfg)
                self.assertAlmostEqual(rows[0]["net_mean_pct"], expected, places=4)
                self.assertAlmostEqual(rows[0]["delisting_recovery_rate"], rate)
                trace = build_trace(scan, cfg)
                self.assertAlmostEqual(trace["trades"][0]["net_return_pct"], expected)
                self.assertAlmostEqual(trace["trades"][0]["delisting_recovery_rate"], rate)
                nav = next(iter(trace["nav_by_key"].values()))
                self.assertAlmostEqual(nav[-1]["cash"], 0.8 * rate)
                self.assertEqual(trace["trades"][0]["exit_date"], 20240105)


class AnnualCacheIsolationTests(unittest.TestCase):
    def case(self):
        scan, cfg = RecoveryPropagationTests.case(self, 1.0)
        cal = scan["calendar"]
        sd = make_sd("sh600001", cal, [10.0] * len(cal))
        scan["stock_map"] = {"sh600001": sd.to_exec()}
        cfg["holding_days"] = 2
        cfg["cost_scenarios"]["high"] = dict(COST_GROSS, buy_fee_pct=10.0, sell_fee_pct=10.0)
        return scan, cfg

    def assert_cached_equals_fresh(self, scan, cfg):
        fresh = dict(scan)
        fresh.pop("_annual_cache", None)
        self.assertEqual(annual_performance(scan, cfg), annual_performance(fresh, cfg))

    def test_cost_capacity_matrix_and_default_cache_reuse(self):
        from research.backtest.runner import evaluate_all
        from research.backtest.walkforward import run_portfolio as execute
        scan, cfg = self.case()
        evaluate_all(scan, cfg, progress=False)
        for cost in ("baseline", "high"):
            for capacity in (1, 2):
                with self.subTest(cost=cost, capacity=capacity):
                    cfg["walk_forward"].update(cost_scenario=cost, capacity=capacity)
                    self.assert_cached_equals_fresh(scan, cfg)
                    if cost == "high" and capacity == 1:
                        self.assertAlmostEqual(annual_performance(scan, cfg)[0]["nav_year_return_pct"],
                                               -18.1818, places=4)
        cfg["walk_forward"].update(cost_scenario="baseline", capacity=1)
        with patch("research.backtest.walkforward.run_portfolio", wraps=execute) as call:
            annual_performance(scan, cfg)
            call.assert_not_called()
        cached = scan["_annual_cache"]["XG1_main"]
        direct_trades, direct_nav = execute(scan["signals"], scan["stock_map"], scan["calendar"],
            cfg["start_date"], cfg["asof"], cfg["cost_scenarios"]["baseline"],
            capacity=1, holding_days=2)
        self.assertEqual(cached["nav"], direct_nav)
        self.assertEqual([{k: v for k, v in t.items() if k != "actual_exit_horizon"}
                          for t in cached["trades"]], direct_trades)

    def test_each_cost_capacity_pair_matches_complete_trades_and_nav(self):
        from research.backtest.config import portfolio_settings
        from research.backtest.runner import evaluate_all
        from research.backtest.walkforward import run_portfolio as execute
        for cost_name in ("baseline", "high"):
            for capacity in (1, 2):
                with self.subTest(cost=cost_name, capacity=capacity):
                    scan, cfg = self.case()
                    cost = cfg["cost_scenarios"][cost_name]
                    cfg["cost_scenarios"] = {cost_name: cost}
                    cfg["default_capacity"] = capacity
                    cfg["walk_forward"].update(cost_scenario=cost_name, capacity=capacity)
                    evaluate_all(scan, cfg, progress=False)
                    cached = scan["_annual_cache"]["XG1_main"]
                    trades, nav = execute(scan["signals"], scan["stock_map"], scan["calendar"],
                        cfg["start_date"], cfg["asof"], cost, capacity=capacity,
                        holding_days=2, delisting_recovery_rate=1.0, **portfolio_settings(cfg))
                    self.assertEqual(cached["nav"], nav)
                    self.assertEqual([{k: v for k, v in t.items() if k != "actual_exit_horizon"}
                                      for t in cached["trades"]], trades)
                    with patch("research.backtest.walkforward.run_portfolio", wraps=execute) as call:
                        annual_performance(scan, cfg)
                        call.assert_not_called()
                    self.assert_cached_equals_fresh(scan, cfg)

    def test_same_cost_name_and_reused_scan_configuration_changes_recompute(self):
        from research.backtest.runner import evaluate_all
        mutations = [
            lambda cfg: cfg["cost_scenarios"]["baseline"].update(buy_fee_pct=10.0, sell_fee_pct=10.0),
            lambda cfg: cfg["walk_forward"].update(capacity=2),
            lambda cfg: cfg.update(holding_days=4),
            lambda cfg: cfg.update(delisting_recovery_rate=0.5),
            lambda cfg: cfg.update(limit_policy="conservative"),
            lambda cfg: cfg["windows"]["full_2016_2026"].__setitem__(0, 20240103),
            lambda cfg: cfg["portfolio_allocation"].update(mode="fixed_slot"),
            lambda cfg: cfg["portfolio_allocation"].update(min_commission_yuan=0.01),
        ]
        from research.backtest.walkforward import run_portfolio as execute
        for index, mutate in enumerate(mutations):
            with self.subTest(mutation=index):
                scan, cfg = self.case()
                evaluate_all(scan, cfg, progress=False)
                mutate(cfg)
                with patch("research.backtest.walkforward.run_portfolio", wraps=execute) as call:
                    annual_performance(scan, cfg)
                    call.assert_called_once()
                self.assert_cached_equals_fresh(scan, cfg)

    def test_input_mutations_and_filtered_windows_do_not_reuse_old_nav(self):
        from research.backtest.runner import evaluate_all
        from research.backtest.walkforward import run_portfolio as execute
        for change in ("signals", "prices", "calendar", "events", "filtered_window"):
            with self.subTest(change=change):
                scan, cfg = self.case()
                if change == "filtered_window":
                    cfg["windows"] = {"train_2016_2020": [cfg["start_date"], cfg["asof"]]}
                    cfg["capacity_window"] = "train_2016_2020"
                    cfg["holding_days"] = 4
                evaluate_all(scan, cfg, progress=False)
                if change == "signals":
                    scan["signals"][0]["signal_date"] = scan["calendar"][1]
                elif change == "prices":
                    scan["stock_map"]["sh600001"].close_raw[2] = 1100
                elif change == "calendar":
                    scan["calendar"].pop()
                elif change == "events":
                    scan["stock_map"]["sh600001"].ca_events[2] = [(1.0, 0.2)]
                with patch("research.backtest.walkforward.run_portfolio", wraps=execute) as call:
                    annual_performance(scan, cfg)
                    call.assert_called_once()
                self.assert_cached_equals_fresh(scan, cfg)


class R6LotSizeAndCapitalTests(unittest.TestCase):
    def test_lot_size_100_whole_lots_min_commission_and_odd_lot_sale(self):
        cost = DEFAULT_CONFIG["cost_scenarios"]["baseline"]
        fill = _buy_fill(2000.0, 10.0, cost, 20240102, 5.0, lot_size=100)
        self.assertTrue(fill["ok"])
        self.assertEqual(fill["shares"], 100.0)
        self.assertEqual(fill["lots"], 1)
        self.assertAlmostEqual(fill["commission"], 5.0, places=9)
        self.assertLessEqual(fill["budget_used"], 2000.0 + 1e-9)
        self.assertAlmostEqual(fill["budget_used"], fill["trade_amount"] + fill["fee_yuan"], places=9)
        bad = _buy_fill(800.0, 10.0, cost, 20240102, 5.0, lot_size=100)
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["fail_reason"], "insufficient_lot")
        # Portfolio: budget 20,000 at price 38.58 -> 5 lots = 500 shares
        cal = [20260101, 20260102, 20260103, 20260104, 20260105]
        sd = make_sd("sh600001", cal, [38.58] * 5)
        trades, nav = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                                    cal, cal[0], cal[-1], COST_GROSS, capacity=5,
                                    holding_days=2, initial_capital=100000.0,
                                    min_commission_yuan=5.0, lot_size=100)
        tr = trades[0]
        self.assertEqual(tr["entry_shares"], 500.0)
        self.assertEqual(tr["entry_lots"], 5)
        self.assertEqual(int(tr["entry_shares"]) % 100, 0)
        self.assertAlmostEqual(tr["slot_budget"], 500 * 38.58 + 5.0, places=6)
        self.assertAlmostEqual(nav[1]["cash"], 100000.0 - (500 * 38.58 + 5.0), places=6)
        # Low capital / 50 slots: one lot unaffordable -> explicit rejection
        trades2, _ = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                                   cal, cal[0], cal[-1], COST_GROSS, capacity=50,
                                   holding_days=2, initial_capital=100000.0,
                                   min_commission_yuan=5.0, lot_size=100)
        self.assertEqual(trades2[0]["status"], "未买入")
        self.assertEqual(trades2[0]["reason"], "insufficient_cash_min_lot")
        # Odd lots from corporate actions sell in one trade (130 shares)
        sd_ca = make_sd("sh600002", cal, [10.0, 10.0, 10.0, 10.0, 10.0])
        sd_ca.ca_events = {2: [(1.3, 0.0)]}
        trades3, _ = run_portfolio([sig(cal[0], "sh600002")], {"sh600002": sd_ca},
                                   cal, cal[0], cal[-1], COST_GROSS, capacity=5,
                                   holding_days=2, initial_capital=10000.0,
                                   min_commission_yuan=5.0, lot_size=100)
        tr3 = trades3[0]
        self.assertEqual(tr3["entry_shares"], 100.0)
        self.assertEqual(tr3["exit_shares"], 130.0)
        self.assertEqual(tr3["status"], "到期")

    def test_xg3_real_account_breakdown_has_integer_lots_and_5_yuan_commission(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["asof"] = 20261223
        cfg["xg3_holding_days"] = 3
        cfg["xg3_fixed_sample"] = dict(DEFAULT_CONFIG["xg3_fixed_sample"])
        cfg["xg3_fixed_sample"]["signal_date"] = 20261218
        cfg["cost_scenarios"] = {"baseline": DEFAULT_CONFIG["cost_scenarios"]["baseline"]}
        sample = load_xg3_sample(cfg)
        self.assertEqual(len(sample), 50)
        cal = [20261214, 20261215, 20261216, 20261217, 20261218,
               20261221, 20261222, 20261223]
        stock_map = {}
        cheap = make_sd(sample[0]["symbol"], cal, [12.0] * len(cal))
        expensive = make_sd(sample[1]["symbol"], cal, [38.0] * len(cal))
        stock_map[sample[0]["symbol"]] = cheap.to_exec()
        stock_map[sample[1]["symbol"]] = expensive.to_exec()
        scan = dict(stock_map=stock_map, calendar=cal)
        rows = xg3_trade_breakdown(scan, cfg, sample=sample)
        self.assertEqual(len(rows), 50 * 3)
        filled = [r for r in rows if r.get("entry_shares") is not None]
        self.assertGreater(len(filled), 0)
        for r in filled:
            self.assertTrue(r["entry_shares_integer"])
            self.assertEqual(int(r["entry_shares"]) % 100, 0)
            self.assertGreaterEqual(float(r["buy_commission_yuan"]), 5.0 - 1e-9)
            if r["status"] in ("到期", "顺延", "止盈", "退市强平"):
                self.assertGreaterEqual(float(r["sell_commission_yuan"]), 5.0 - 1e-9)
        low_cap = [r for r in rows if float(r["capital_yuan"]) == 100000.0]
        self.assertTrue(any(r["reason"] == "insufficient_cash_min_lot" for r in low_cap))
        self.assertTrue(any(r["entry_lots"] and r["entry_lots"] >= 1 for r in low_cap))
        high_cap = [r for r in rows if float(r["capital_yuan"]) == 2000000.0]
        self.assertGreaterEqual(sum(1 for r in high_cap if r.get("entry_shares") is not None), 2)


class R6WalkForwardAndAnnualTests(unittest.TestCase):
    def test_walk_forward_covers_2018_2026_with_true_expanding_rows(self):
        base = date(2016, 1, 4)
        cal = []
        cur = base
        while len(cal) < 2669:
            if cur.weekday() < 5:
                cal.append(int(cur.strftime("%Y%m%d")))
            cur += timedelta(days=1)
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["asof"] = cal[-1]
        cfg["start_date"] = 20160101
        folds = build_walk_forward_folds(cal, cfg)
        self.assertGreaterEqual(len(folds), 15)
        self.assertLess(folds[0]["test_start"], 20190101)
        self.assertEqual(folds[-1]["test_end"], cal[-1])
        self.assertTrue(folds[-1]["partial_final_fold"])
        self.assertEqual(len({f["test_start"] for f in folds}), len(folds))
        self.assertEqual(len({f["fold_id"] for f in folds}), len(folds))
        for i, f in enumerate(folds):
            self.assertEqual(f["mode"], "purged_walk_forward")
            self.assertEqual(f["purge_gap"], 40)
            self.assertEqual(f["train_rows_rolling"], 500)
            self.assertEqual(f["train_rows_expanding"],
                             cal.index(f["train_end_expanding"])
                             - cal.index(f["train_start_expanding"]) + 1)
            self.assertEqual(f["train_rows_expanding"], 500 + i * 120)
            if i:
                self.assertGreater(f["train_start_rolling"], folds[i - 1]["train_start_rolling"])
                self.assertEqual(cal.index(f["test_start"]),
                                 cal.index(folds[i - 1]["test_end"]) + 1)

    def test_annual_performance_outputs_natural_years(self):
        cal = _weekdays_between(20200101, 20211231)[:300]
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["asof"] = cal[-1]
        cfg["start_date"] = cal[0]
        cfg["holding_days"] = 3
        cfg["purge_days"] = 3
        cfg["max_defer_days"] = 2
        cfg["default_capacity"] = 1
        cfg["capacity_window"] = "full_2016_2026"
        cfg["windows"] = {"full_2016_2026": [cal[0], cal[-1]]}
        cfg["cost_scenarios"] = {"gross": DEFAULT_CONFIG["cost_scenarios"]["gross"]}
        cfg["walk_forward"] = dict(enabled=True, modes=["rolling"], train_days=60,
                                   valid_days=15, test_days=15, step_days=15,
                                   variants=["T"], cost_scenario="gross", capacity=1)
        sd = make_sd("sh600001", cal, [10.0] * len(cal))
        sigs = [dict(strategy="T", scope="mainboard", variant="baseline", variant_key="T",
                     kind="test", signal_date=d, symbol="sh600001", is_active=True,
                     is_st_current=False, has_holder=True, board="SH_MAIN",
                     field_stratum="field_complete_verified") for d in cal]
        scan = dict(signals=sigs, stock_map={"sh600001": sd.to_exec()}, calendar=cal,
                    index_close={d: 100.0 + i * 0.01 for i, d in enumerate(cal)},
                    index_bars={}, coverage={})
        rows = annual_performance(scan, cfg)
        years = sorted({int(str(d)[:4]) for d in cal})
        self.assertEqual(len(rows), len(years))
        self.assertEqual([r["year"] for r in rows], years)
        for r in rows:
            self.assertEqual(r["variant_key"], "T")
            self.assertIsNotNone(r["nav_year_return_pct"])


class R6StatisticsTests(unittest.TestCase):
    def test_ppw_optimal_block_length_properties_and_auto_bootstrap(self):
        rng = np.random.default_rng(42)
        eps = rng.normal(0, 1, 800)
        ar = np.zeros(800)
        for i in range(1, 800):
            ar[i] = 0.8 * ar[i - 1] + eps[i]
        ppw_ar = optimal_block_length(ar)
        self.assertFalse(ppw_ar["insufficient_sample"])
        self.assertGreater(ppw_ar["stationary"], 1.0)
        self.assertLessEqual(ppw_ar["stationary"], ppw_ar["b_max"])
        self.assertGreaterEqual(ppw_ar["circular"], ppw_ar["stationary"])
        white = optimal_block_length(rng.normal(0, 1, 800))
        self.assertLess(white["stationary"], ppw_ar["stationary"])
        self.assertTrue(optimal_block_length([1, 2, 3])["insufficient_sample"])
        # aggregate_group auto block length = max(ppw, holding_days) and CAGRs
        r = 0.0004 + 0.02 * rng.normal(0, 1, 80)
        r = np.clip(r, -0.09, 0.09)
        nav = 100.0 * np.cumprod(1.0 + r)
        dates = [20200101 + i for i in range(len(nav))]
        nav_rows = [dict(date=d, nav=float(v), cash=0.0, position_value=float(v),
                         open_positions=1) for d, v in zip(dates, nav)]
        agg = aggregate_group([], nav_rows, dict(total_return_pct=0.0, daily_returns={}),
                              capacity=1, regime="all",
                              bootstrap_cfg={"resamples": 120, "block_length": "ppw_optimal",
                                             "seed": 7, "method": "stationary",
                                             "batch_method": "iid_signal_day"},
                              holding_days=20)
        self.assertTrue(agg["bootstrap_block_length_rule"].startswith("max(ppw_stationary"))
        self.assertGreaterEqual(agg["bootstrap_mean_block_length"], 20)
        self.assertIsNotNone(agg["ppw_block_length_stationary"])
        self.assertIsNotNone(agg["bootstrap_nav_cagr_ci_low"])
        self.assertIsNotNone(agg["bootstrap_nav_cagr_ci_high"])
        self.assertIsNotNone(agg["bootstrap_nav_sharpe_ci_low"])
        self.assertIsNotNone(agg["bootstrap_nav_mean_daily_ci_low"])
        expected_cagr = ((nav[-1] / nav[0]) ** (252.0 / (len(nav_rows) - 1)) - 1.0) * 100.0
        self.assertAlmostEqual(agg["nav_cagr_pct"], expected_cagr, places=3)
        self.assertIn("exponentially amplified", agg["bootstrap_cumulative_ci_note"])
        explicit = aggregate_group([], nav_rows, dict(total_return_pct=0.0, daily_returns={}),
                                   capacity=1, regime="all",
                                   bootstrap_cfg={"resamples": 30, "block_length": 5,
                                                  "seed": 7}, holding_days=20)
        self.assertEqual(explicit["bootstrap_mean_block_length"], 5)
        self.assertEqual(explicit["bootstrap_block_length_rule"], "explicit_block_length")

    def test_conditional_regime_uses_full_window_sharpe_and_segment_bootstrap(self):
        dates = [20260101 + i for i in range(9)]
        rets = np.array([0.02, -0.01, 0.03, 0.0, 0.0, 0.015, -0.02, 0.025])
        nav = [50.0]
        for r in rets:
            nav.append(nav[-1] * (1.0 + r))
        flags = [0, 1, 1, 0, 0, 1, 1, 1, 0]
        nav_rows = [dict(date=d, nav=float(v), cash=0.0, position_value=float(v),
                         open_positions=f) for d, v, f in zip(dates, nav, flags)]
        reg = {d: "strong" for d in dates}
        bench = dict(daily_returns={d: 0.0 for d in dates}, total_return_pct=0.0,
                     maxdd_pct=0.0, rule="fixture")
        agg = aggregate_group([], nav_rows, bench, 1, bootstrap_cfg={"resamples": 80},
                              regime="strong", regime_by_date=reg,
                              holding_days=2)
        self.assertEqual(agg["cond_regime_holding_days"], 5)
        self.assertEqual(agg["cond_regime_exposure_segments"], 2)
        self.assertEqual(agg["cond_regime_bootstrap_method"], "iid_holding_segment")
        self.assertAlmostEqual(agg["cond_regime_nav_sharpe"], agg["sharpe"], places=4)
        self.assertAlmostEqual(agg["cond_regime_full_window_sharpe"], agg["sharpe"], places=4)
        self.assertAlmostEqual(agg["sharpe"],
                               round(annualized_sharpe(np.diff(nav) / np.array(nav[:-1])), 4),
                               places=4)
        hold_mask = np.array(flags[1:], dtype=bool)
        exposure_only_sharpe = annualized_sharpe((np.diff(nav) / np.array(nav[:-1]))[hold_mask])
        self.assertNotAlmostEqual(agg["cond_regime_nav_sharpe"], exposure_only_sharpe, places=2)
        self.assertIn("holding-segment", agg["regime_holding_day_rule"])
        self.assertIsNotNone(agg["cond_regime_bootstrap_cum_ci_low"])

    def test_t_minus_1_open_aligned_regime_benchmark_and_prev_close_comparison(self):
        from research.backtest.metrics import aligned_regime_benchmark, benchmark_window
        days = [20240102, 20240103, 20240104, 20240105, 20240108]
        closes = [100.0, 102.0, 104.0, 103.0, 106.0]
        opens = [100.0, 101.0, 102.5, 103.5, 104.0]
        index_close = {d: c for d, c in zip(days, closes)}
        index_bars = {d: dict(open=o, high=max(o, c), low=min(o, c), close=c)
                      for d, o, c in zip(days, opens, closes)}
        reg = {days[0]: "strong", days[1]: "strong", days[2]: "weak",
               days[3]: "strong", days[4]: "weak"}
        bench = benchmark_window(index_close, days)
        aligned = aligned_regime_benchmark(bench, reg, "strong", days,
                                           cost=COST_BASE, index_bars=index_bars)
        r1 = closes[1] / opens[1] - 1.0
        r2 = closes[2] / closes[1] - 1.0
        r3 = opens[3] / closes[2] - 1.0
        r4 = closes[4] / opens[4] - 1.0
        gross_expected = ((1 + r1) * (1 + r2) * (1 + r3) * (1 + r4) - 1.0) * 100.0
        self.assertAlmostEqual(aligned["gross_total_return_pct"], gross_expected, places=6)
        self.assertEqual(aligned["entries"], 2)
        self.assertEqual(aligned["exits"], 2)
        self.assertTrue(aligned["cost_applied"])
        self.assertLess(aligned["total_return_pct"], aligned["gross_total_return_pct"])
        self.assertEqual(aligned["rule"], "causal_t_minus_1_regime_open_aligned_switch_cost")
        self.assertEqual(aligned["alignment_mode"], "t_minus_1_close_state_to_t_open_execution")
        # prev_close_to_close comparison retained: exposure days 1,2,4
        pc1 = closes[1] / closes[0] - 1.0
        pc2 = closes[2] / closes[1] - 1.0
        pc4 = closes[4] / closes[3] - 1.0
        prev_gross = ((1 + pc1) * (1 + pc2) * (1 + pc4) - 1.0) * 100.0
        self.assertAlmostEqual(aligned["prev_close_to_close_gross_total_return_pct"],
                               prev_gross, places=6)
        self.assertNotAlmostEqual(aligned["gross_total_return_pct"], prev_gross, places=2)
        # entry day net charges buy leg; exit day net charges sell leg
        buy_fee, sell_fee, slip = 0.001, 0.001, 0.001
        expected_net_d1 = (1 + r1) * (1 - buy_fee) * (1 - slip) - 1.0
        self.assertAlmostEqual(aligned["daily_returns"][days[1]], expected_net_d1, places=9)
        expected_net_d3 = (1 + r3) * (1 - sell_fee) * (1 - slip) - 1.0
        self.assertAlmostEqual(aligned["daily_returns"][days[3]], expected_net_d3, places=9)

    def test_dsr_holm_bonferroni_and_multiple_testing_table(self):
        holm = holm_bonferroni([0.01, 0.04, 0.03, None])
        self.assertAlmostEqual(holm[0], 0.03, places=9)
        self.assertAlmostEqual(holm[2], 0.06, places=9)
        self.assertAlmostEqual(holm[1], 0.06, places=9)
        self.assertIsNone(holm[3])
        d_lo = deflated_sharpe_ratio(0.05, 1000, 0.1, 3.5, 25, 0.0004)
        d_hi = deflated_sharpe_ratio(0.15, 1000, 0.1, 3.5, 25, 0.0004)
        self.assertTrue(0.0 <= d_lo < d_hi <= 1.0)
        d_more = deflated_sharpe_ratio(0.15, 1000, 0.1, 3.5, 500, 0.0004)
        self.assertLess(d_more, d_hi)
        rows = []
        for i, vkey in enumerate(sorted(VARIANT_META)):
            meta = VARIANT_META[vkey]
            rows.append(dict(variant_key=vkey, strategy=meta[0], scope=meta[1],
                             variant=meta[2], window="full_2016_2026",
                             cost_scenario="baseline", regime="all",
                             nav_days=1000, sharpe=-0.5 + 0.08 * i,
                             nav_total_return_pct=10.0 + i, nav_cagr_pct=1.0,
                             nav_return_skewness=0.1, nav_return_kurtosis=3.5,
                             low_sample=False))
        out = multiple_testing_rows(rows, n_trials=25)
        self.assertEqual(len(out), 25)
        self.assertTrue(all(r["n_trials"] == 25 for r in out))
        for r in out:
            if r["holm_adjusted_p"] is not None:
                self.assertGreaterEqual(r["holm_adjusted_p"] + 1e-12,
                                        r["p_value_one_sided"])
                self.assertEqual(r["holm_reject_alpha_005"],
                                 r["holm_adjusted_p"] < 0.05)
            if r["dsr_probability"] is not None:
                self.assertTrue(0.0 <= r["dsr_probability"] <= 1.0)


class R6DiagnosticsTests(unittest.TestCase):
    def test_delisted_filter_funnel_flags_implicit_survivorship(self):
        raw = {
            ("XG1", "legacy"): {"active": [100, 90, 80, 70, 70],
                                "delisted": [50, 40, 10, 0, 0],
                                "top_ok_applied": False},
            ("XG4", "mainboard"): {"active": [200, 150, 120, 100, 60],
                                   "delisted": [20, 15, 10, 8, 2],
                                   "top_ok_applied": True},
        }
        scan = dict(filter_funnel_raw=raw)
        cfg = dict(start_date=20160101, asof=20261228)
        rows, summary = accumulate_filter_funnel(scan, cfg)
        self.assertEqual(len(rows), 10)
        xg1 = summary[("XG1", "legacy")]
        self.assertTrue(xg1["implicit_survivorship_warning"])
        self.assertAlmostEqual(xg1["delisted_retention_pct"], 0.0)
        self.assertAlmostEqual(xg1["active_retention_pct"], 70.0)
        self.assertIn("隐性幸存者偏差警示", xg1["implicit_survivorship_note"])
        xg4 = summary[("XG4", "mainboard")]
        self.assertFalse(xg4["implicit_survivorship_warning"])
        self.assertAlmostEqual(xg4["delisted_retention_pct"], 10.0)
        xg1_top = [r for r in rows if r["strategy"] == "XG1" and r["stage"] == "f239_f264_top_ok"][0]
        self.assertFalse(xg1_top["stage_applied"])
        xg4_top = [r for r in rows if r["strategy"] == "XG4" and r["stage"] == "f239_f264_top_ok"][0]
        self.assertTrue(xg4_top["stage_applied"])
        self.assertEqual(xg4_top["delisted_signals_removed"], 6)
        # summary peer attachment
        summary_rows = [dict(strategy="XG1", scope="legacy", variant_key="XG1_legacy",
                             window="full_2016_2026", cost_scenario="baseline",
                             regime="all", capacity=5, nav_total_return_pct=50.0),
                        dict(strategy="XG1", scope="price_only", variant_key="XG1_price_only_all",
                             window="full_2016_2026", cost_scenario="baseline",
                             regime="all", capacity=5, nav_total_return_pct=-20.0,
                             signals=10, completed_trades=5, net_mean_pct=-1.0)]
        _attach_survivorship_peers(summary_rows, summary)
        r = summary_rows[0]
        self.assertEqual(r["peer_price_only_all_variant_key"], "XG1_price_only_all")
        self.assertAlmostEqual(r["peer_gap_nav_total_return_pct"], 70.0)
        self.assertTrue(r["implicit_survivorship_warning"])
        self.assertEqual(r["delisted_core_signals"], 50)
        self.assertEqual(r["delisted_retained_signals"], 0)

    def test_xg3_limit_runs_receives_real_adjust_events(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["asof"] = 20261223
        cfg["xg3_holding_days"] = 3
        cfg["cost_scenarios"] = {"baseline": DEFAULT_CONFIG["cost_scenarios"]["baseline"]}
        sample = load_xg3_sample(cfg)
        self.assertEqual(len(sample), 50)
        cal = _weekdays_between(20260101, 20261223)[-240:]
        self.assertIn(20261218, cal)
        sd = make_sd(sample[0]["symbol"], cal, [10.0] * len(cal))
        ev_date = int(cal[100])
        sd.adjust_events = [(ev_date, 1.1, 0.0)]
        exec_sd = sd.to_exec()
        self.assertEqual(len(exec_sd.adjust_events), 1)
        stock_map = {rec["symbol"]: exec_sd for rec in sample}
        calendar = [20261214, 20261215, 20261216, 20261217, 20261218,
                    20261221, 20261222, 20261223]
        index_close = {d: 4000.0 + i for i, d in enumerate(calendar)}
        index_bars = {d: dict(open=4000.0 + i, high=4010.0 + i, low=3990.0 + i,
                              close=4000.0 + i, volume=1.0)
                      for i, d in enumerate(calendar)}
        scan = dict(signals=[], stock_map=stock_map, calendar=calendar,
                    index_close=index_close, index_bars=index_bars, coverage={})
        rows, checks = evaluate_xg3_fixed(scan, cfg)
        self.assertEqual(len(rows), 2)  # tp None/10 x 1 cost scenario
        self.assertTrue(checks["limit_runs_events_passed"])
        self.assertEqual(checks["limit_runs_events_symbols"], 50)
        self.assertEqual(checks["limit_runs_events_total"], 50)
        self.assertEqual(checks["limit_runs_events_source"].split()[0], "stock.adjust_events")
        self.assertNotIn("未传入 adjust_events", checks["note"])

    def test_share_capital_series_independent_of_row_insertion_order(self):
        from pit import load_share_capital_series

        def build(order):
            con = sqlite3.connect(":memory:")
            con.executescript("""
                CREATE TABLE share_capital(symbol TEXT, date INTEGER, float_a_shares INTEGER,
                    total_shares INTEGER, source TEXT);
                CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER, f314 REAL);
            """)
            cap_rows = [
                ("a", 20240201, 150_000_000, 160_000_000, "gbbq"),
                ("a", 20231231, 100_000_000, 110_000_000, "gpcw"),
                ("a", 20240630, 160_000_000, 170_000_000, "gpcw"),
                ("b", 20250101, 100_000_000, 110_000_000, "gbbq"),
                ("b", 20250101, 120_000_000, 130_000_000, "gbbq"),
            ]
            fin_rows = [("a", 20231231, 20240430, 240428.0),
                        ("a", 20240630, 20240830, 240828.0)]
            if order == "reverse":
                cap_rows = list(reversed(cap_rows))
                fin_rows = list(reversed(fin_rows))
            con.executemany("INSERT INTO share_capital VALUES(?,?,?,?,?)", cap_rows)
            con.executemany("INSERT INTO financials VALUES(?,?,?,?)", fin_rows)
            con.commit()
            out = load_share_capital_series(con, 20250510, allow_gpcw=True)
            con.close()
            return out

        a = build("forward")
        b = build("reverse")
        self.assertEqual(json.dumps(a, sort_keys=True, ensure_ascii=False),
                         json.dumps(b, sort_keys=True, ensure_ascii=False))
        pit_src = (_ROOT / "research" / "weekly" / "pit.py").read_text(encoding="utf-8")
        self.assertIn("sorted(candidates.items()", pit_src)

    def test_data_loader_reports_skipped_invalid_ohlc_and_adjust_anomaly(self):
        con = sqlite3.connect(":memory:")
        con.executescript("""
            CREATE TABLE daily_prices(symbol TEXT, date INTEGER, open_raw INTEGER, high_raw INTEGER,
                low_raw INTEGER, close_raw INTEGER, amount_yuan REAL, volume_shares INTEGER);
            CREATE TABLE adjust_events(symbol TEXT, date INTEGER, source TEXT, seq INTEGER,
                m_factor REAL, c_amount REAL);
        """)
        con.executemany("INSERT INTO daily_prices VALUES(?,?,?,?,?,?,?,?)", [
            ("bad_oh", 20260101, 0, 1000, 990, 1000, 1e8, 1000),
            ("bad_oh", 20260102, 1000, 1000, 990, 1000, 1e8, 1000),
            ("bad_ca", 20260101, 1000, 1000, 990, 1000, 1e8, 1000),
            ("bad_ca", 20260102, 1000, 1000, 990, 1000, 1e8, 1000),
        ])
        con.execute("INSERT INTO adjust_events VALUES('bad_ca',20260102,'gbbq',0,0.0,0.0)")
        con.commit()
        stats = {}
        meta_bad_oh = dict(symbol="bad_oh", code="1", name="测试", board="SH_MAIN",
                           active_status="active", is_st_current=False, is_main=True,
                           is_legacy_board=True, is_active=True)
        meta_bad_ca = dict(meta_bad_oh, symbol="bad_ca", code="2")
        self.assertIsNone(load_stock_data(con, meta_bad_oh, 20260101, 20260105,
                                          skip_stats=stats))
        self.assertIsNone(load_stock_data(con, meta_bad_ca, 20260101, 20260105,
                                          skip_stats=stats))
        con.close()
        self.assertEqual(stats.get("invalid_nonpositive_ohlc"), 1)
        self.assertEqual(stats.get("adjust_anomaly"), 1)

    def test_no_legacy_candidate_references_in_source_config_tests(self):
        forbidden = ["candidate-" + "2026-12-27-", "acceptance_" + "r4",
                     "CANDIDATE_" + "ROOT", "formulas_" + "readonly"]
        roots = [_ROOT / "research_cli.py", _ROOT / "README.md", _ROOT / "README.en.md",
                 _ROOT / ".gitignore"]
        files = [p for p in roots if p.exists()]
        for base in (_ROOT / "research", _ROOT / "scripts"):
            for p in base.rglob("*"):
                if p.is_file() and "__pycache__" not in p.parts and "fixtures" not in p.parts:
                    if p.suffix == ".py" or p.name.lower().startswith("readme"):
                        files.append(p)
        hits = []
        for p in files:
            text = p.read_text(encoding="utf-8", errors="ignore")
            for token in forbidden:
                if token in text:
                    hits.append((p.relative_to(_ROOT).as_posix(), token))
        self.assertEqual(hits, [], hits)


if __name__ == "__main__":
    unittest.main()
