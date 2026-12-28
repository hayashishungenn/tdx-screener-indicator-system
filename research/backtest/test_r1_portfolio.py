"""Synthetic counterexample matrix for unified NAV, execution boundaries and PIT."""
import sys
import unittest
from pathlib import Path

import numpy as np

_ROOT = Path(__file__).resolve().parents[2]
_HERE = Path(__file__).resolve().parent
for _p in (_ROOT, _HERE, _ROOT / "research", _ROOT / "research" / "weekly"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from adjustment import causal_adjust
from research.backtest.data import StockData, pit_fin_arrays
from research.backtest.metrics import aggregate_group, block_bootstrap_ci
from research.backtest.portfolio import run_portfolio

COST_GROSS = dict(roundtrip_fee_pct=0.0, buy_fee_pct=0.0, sell_fee_pct=0.0,
                  slippage_one_way_bps=0.0)
COST_BASE = dict(roundtrip_fee_pct=0.20, buy_fee_pct=0.10, sell_fee_pct=0.10,
                 slippage_one_way_bps=10.0)


def make_sd(symbol, dates, closes, opens=None, highs=None, lows=None,
            raw_opens=None, raw_closes=None, raw_lows=None, refs=None,
            limit_pct=0.10, status="active", board="SH_MAIN", is_st=False):
    dates = np.asarray(dates, dtype=int)
    c = np.asarray(closes, dtype=float)
    o = np.asarray(opens if opens is not None else closes, dtype=float)
    h = np.asarray(highs if highs is not None else np.maximum(o, c), dtype=float)
    l = np.asarray(lows if lows is not None else np.minimum(o, c), dtype=float)
    ro = np.asarray(raw_opens if raw_opens is not None else o, dtype=int)
    rc = np.asarray(raw_closes if raw_closes is not None else c, dtype=int)
    rl = np.asarray(raw_lows if raw_lows is not None else l, dtype=int)
    ref = np.asarray(refs if refs is not None else rc, dtype=int)
    n = len(dates)
    adj = dict(open_adj=o * 100.0, high_adj=h * 100.0, low_adj=l * 100.0,
               close_adj=c * 100.0, ref_raw=ref)
    raw = np.column_stack([ro, np.maximum(ro, rc), rl, rc])
    fin = dict(holders=np.zeros(n), f239=np.zeros(n), f264=np.zeros(n),
               has_holder=np.zeros(n, dtype=bool), report_date=np.zeros(n, dtype=int))
    meta = dict(symbol=symbol, code=symbol[2:], name="测试", board=board,
                active_status=status, is_st_current=is_st, is_main=board in ("SH_MAIN", "SZ_MAIN"),
                is_legacy_board=True, is_active=status == "active")
    return StockData(meta, dates, adj, raw, np.full(n, 1e8), np.full(n, 1e6),
                     np.full(n, 1e8), fin, np.full(n, limit_pct, dtype=np.float32))


def sig(day, sym, priority=0):
    return dict(strategy="T", scope="legacy", variant="baseline", variant_key="T",
                signal_date=day, symbol=sym, priority=priority,
                is_active=True, is_st_current=False, has_holder=True)


class UnifiedPortfolioTests(unittest.TestCase):
    def test_01_suspension_entry_rejected_and_exit_deferred(self):
        cal = [20260101, 20260102, 20260103, 20260104, 20260105, 20260106]
        # entry day 20260102 missing -> unfilled
        sd_a = make_sd("sh600001", [20260101, 20260103, 20260104], [10, 10, 10])
        trades, nav = run_portfolio([sig(20260101, "sh600001")], {"sh600001": sd_a},
                                    cal, 20260101, 20260106, COST_GROSS, capacity=5,
                                    holding_days=3)
        self.assertEqual(trades[0]["status"], "未买入")
        self.assertIn("suspension", trades[0]["reason"])
        self.assertAlmostEqual(nav[-1]["nav"], 1.0)
        # target day 20260104 missing, next bar 20260105 -> deferred
        sd_b = make_sd("sh600002", [20260101, 20260102, 20260103, 20260105], [10, 10, 10, 10])
        trades, _ = run_portfolio([sig(20260101, "sh600002")], {"sh600002": sd_b},
                                  cal, 20260101, 20260106, COST_GROSS, capacity=5,
                                  holding_days=3)
        self.assertEqual(trades[0]["status"], "顺延")
        self.assertEqual(trades[0]["exit_date"], 20260105)
        self.assertEqual(trades[0]["defer_days"], 1)

    def test_02_limit_up_reject_and_limit_down_defer(self):
        cal = [20260101, 20260102, 20260103, 20260104, 20260105]
        # ref=10.00, open=11.00 = limit up -> reject
        sd_up = make_sd("sh600001", cal[:3], [10, 11, 11],
                        raw_opens=[1000, 1100, 1100], raw_closes=[1000, 1100, 1100],
                        refs=[1000, 1000, 1100])
        trades, _ = run_portfolio([sig(20260101, "sh600001")], {"sh600001": sd_up},
                                  cal, 20260101, 20260103, COST_GROSS, capacity=5,
                                  holding_days=3)
        self.assertEqual(trades[0]["status"], "未买入")
        self.assertEqual(trades[0]["reason"], "limit_up/open")
        # target day 20260104 closes at low limit down 9.00 -> defer to 20260105
        sd_dn = make_sd("sh600002", cal, [10, 10, 10, 9.0, 9.5],
                        opens=[10, 10, 10, 9.0, 9.5], lows=[10, 10, 10, 9.0, 9.5],
                        raw_opens=[1000, 1000, 1000, 900, 950],
                        raw_closes=[1000, 1000, 1000, 900, 950],
                        raw_lows=[1000, 1000, 1000, 900, 950],
                        refs=[1000, 1000, 1000, 1000, 900])
        trades, _ = run_portfolio([sig(20260101, "sh600002")], {"sh600002": sd_dn},
                                  cal, 20260101, 20260105, COST_GROSS, capacity=5,
                                  holding_days=3)
        self.assertEqual(trades[0]["status"], "顺延")
        self.assertEqual(trades[0]["exit_date"], 20260105)

    def test_03_delisting_during_holding_uses_last_price(self):
        cal = [20260101, 20260102, 20260103, 20260104, 20260105]
        sd = make_sd("sh600001", cal[:3], [10, 10, 8], status="delisted")
        trades, _ = run_portfolio([sig(20260101, "sh600001")], {"sh600001": sd},
                                  cal, 20260101, 20260105, COST_GROSS, capacity=5,
                                  holding_days=3)
        # R3-FIX-3: delisting forced liquidation carries explicit status.
        self.assertEqual(trades[0]["status"], "退市强平")
        self.assertEqual(trades[0]["reason"], "退市最后价")
        self.assertAlmostEqual(trades[0]["net_return_pct"], -20.0, places=6)

    def test_04_corporate_actions_are_causal_and_seq_ordered(self):
        dates = [20260101, 20260102, 20260103, 20260104]
        o = h = l = c = [2000, 2000, 1100, 1200]
        # 10送10 on 20260103 plus future dividend beyond asof must not rewrite prefix
        adj = causal_adjust(dates, o, h, l, c, [(20260103, 2.0, 0.0)])
        self.assertAlmostEqual(adj["close_adj"][0], 2000.0)
        self.assertAlmostEqual(adj["close_adj"][2], 2200.0)
        prefix = causal_adjust(dates[:3], o[:3], h[:3], l[:3], c[:3], [(20260103, 2.0, 0.0)])
        np.testing.assert_allclose(adj["close_adj"][:3], prefix["close_adj"])
        # rights issue negative cash and same-day seq order
        one = causal_adjust([1, 2], [523, 523], [523, 523], [523, 523],
                            [523, 523], [(2, 1.4, -1.344)])
        self.assertAlmostEqual(one["ref_raw"][1], 470)
        a = causal_adjust([1, 2], [1200, 600], [1200, 600], [1200, 600],
                          [1200, 600], [(2, 1.0, 0.5), (2, 1.2, 0.0)])
        b = causal_adjust([1, 2], [1200, 600], [1200, 600], [1200, 600],
                          [1200, 600], [(2, 1.2, 0.0), (2, 1.0, 0.5)])
        self.assertFalse(np.allclose(a["close_adj"], b["close_adj"]))

    def test_05_partial_pending_batch_marks_to_market(self):
        cal = [20260101, 20260102, 20260103, 20260104, 20260105]
        sd_a = make_sd("sh600001", cal, [10, 10, 10, 10, 10])
        # b suspended at target day 20260104, still pending at end
        sd_b = make_sd("sh600002", [20260101, 20260102, 20260103], [10, 10, 9])
        trades, nav = run_portfolio(
            [sig(20260101, "sh600001"), sig(20260101, "sh600002")],
            {"sh600001": sd_a, "sh600002": sd_b}, cal, 20260101, 20260105,
            COST_GROSS, capacity=2, holding_days=3)
        by = {t["symbol"]: t for t in trades}
        self.assertEqual(by["sh600001"]["status"], "到期")
        self.assertEqual(by["sh600002"]["status"], "待退出")
        self.assertIsNotNone(by["sh600002"]["pending_mtm_pct"])
        # pending mark stays in NAV instead of vanishing
        self.assertAlmostEqual(nav[-1]["position_value"], 0.45, places=6)
        self.assertAlmostEqual(nav[-1]["nav"], 0.95, places=6)

    def test_loss_then_reentry_never_overdraws_cash(self):
        cal = [20260101, 20260102, 20260103, 20260104, 20260105, 20260106]
        sd_a = make_sd("sh600001", cal, [10, 10, 5, 5, 5, 5])
        sd_b = make_sd("sh600002", cal, [10, 10, 10, 10, 10, 10])
        trades, nav = run_portfolio(
            [sig(20260101, "sh600001"), sig(20260104, "sh600002")],
            {"sh600001": sd_a, "sh600002": sd_b}, cal, 20260101, 20260106,
            COST_GROSS, capacity=1, holding_days=3)
        self.assertTrue(all(r["cash"] >= -1e-12 and r["nav"] > 0 for r in nav))
        filled = [t for t in trades if t["entry_date"] is not None]
        self.assertEqual(len(filled), 2)
        self.assertAlmostEqual(filled[1]["slot_budget"], 0.5, places=9)

    def test_overlapping_same_symbol_signal_does_not_overwrite_position(self):
        cal = [20260101, 20260102, 20260103, 20260104, 20260105]
        sd = make_sd("sh600001", cal, [10, 10, 11, 11, 11])
        trades, nav = run_portfolio(
            [sig(20260101, "sh600001"), sig(20260102, "sh600001")],
            {"sh600001": sd}, cal, 20260101, 20260105, COST_GROSS,
            capacity=5, holding_days=3)
        self.assertTrue(any(t["reason"] == "already_held" for t in trades))
        self.assertTrue(all(r["cash"] >= -1e-12 and r["nav"] > 0 for r in nav))

    def test_06_overlap_slots_and_deterministic_tie_break(self):
        cal = [20260101, 20260102, 20260103, 20260104, 20260105, 20260106]
        sd_a = make_sd("sh600001", cal, [10, 10, 11, 11, 11, 11])
        sd_b = make_sd("sh600002", cal, [20, 20, 22, 22, 22, 22])
        smap = {"sh600001": sd_a, "sh600002": sd_b}
        trades1, nav1 = run_portfolio(
            [sig(20260101, "sh600002"), sig(20260101, "sh600001"), sig(20260103, "sh600002")],
            smap, cal, 20260101, 20260106, COST_GROSS, capacity=1, holding_days=4)
        trades2, nav2 = run_portfolio(
            [sig(20260103, "sh600002"), sig(20260101, "sh600001"), sig(20260101, "sh600002")],
            smap, cal, 20260101, 20260106, COST_GROSS, capacity=1, holding_days=4)
        self.assertEqual(trades1, trades2)
        self.assertEqual(nav1, nav2)
        filled = [t for t in trades1 if t["entry_date"] is not None]
        self.assertEqual(len(filled), 1)  # slot occupied until target day 20260104 close
        self.assertTrue(any(t["reason"] == "capacity_slots_full" for t in trades1))

    def test_07_capacity_changes_fill_and_nav(self):
        cal = [20260101, 20260102, 20260103, 20260104]
        sd_a = make_sd("sh600001", cal, [10, 10, 11, 11])
        sd_b = make_sd("sh600002", cal, [20, 20, 24, 24])
        smap = {"sh600001": sd_a, "sh600002": sd_b}
        sigs = [sig(20260101, "sh600001"), sig(20260101, "sh600002")]
        t1, n1 = run_portfolio(sigs, smap, cal, 20260101, 20260104, COST_GROSS,
                               capacity=1, holding_days=3)
        t2, n2 = run_portfolio(sigs, smap, cal, 20260101, 20260104, COST_GROSS,
                               capacity=2, holding_days=3)
        self.assertEqual(sum(1 for t in t1 if t["entry_date"] is not None), 1)
        self.assertEqual(sum(1 for t in t2 if t["entry_date"] is not None), 2)
        self.assertGreater(n2[-1]["nav"], n1[-1]["nav"])

    def test_08_t_plus_one_never_sells_on_entry_day(self):
        sd = make_sd("sh600001", [20260101, 20260102], [10, 10])
        trades, _ = run_portfolio([sig(20260101, "sh600001")], {"sh600001": sd},
                                  [20260101, 20260102], 20260101, 20260102,
                                  COST_GROSS, capacity=5, holding_days=1)
        self.assertEqual(trades[0]["status"], "待退出")
        self.assertIsNone(trades[0]["exit_date"])
        sd2 = make_sd("sh600001", [20260101, 20260102, 20260103], [10, 10, 11])
        trades2, _ = run_portfolio([sig(20260101, "sh600001")], {"sh600001": sd2},
                                   [20260101, 20260102, 20260103], 20260101, 20260103,
                                   COST_GROSS, capacity=5, holding_days=1)
        self.assertEqual(trades2[0]["status"], "到期")
        self.assertGreater(trades2[0]["exit_date"], trades2[0]["entry_date"])

    def test_09_daily_mtm_charges_entry_and_exit_costs_without_jump(self):
        cal = [20260101, 20260102, 20260103, 20260104]
        sd = make_sd("sh600001", cal, [10, 10, 11, 11])
        trades, nav = run_portfolio([sig(20260101, "sh600001")], {"sh600001": sd},
                                    cal, 20260101, 20260104, COST_BASE,
                                    capacity=1, holding_days=3)
        entry_price = 10 * 1.001
        buy_fee = 0.001
        shares = 1.0 / (entry_price * (1 + buy_fee))
        expected_day1_nav = shares * 10
        expected_day2_nav = shares * 11
        self.assertAlmostEqual(nav[1]["nav"], expected_day1_nav, places=9)
        self.assertAlmostEqual(nav[2]["nav"], expected_day2_nav, places=9)
        self.assertLess(nav[1]["nav"], 1.0)  # entry slippage+fee already deducted
        expected_exit_nav = shares * 11 * (1 - 0.001) * (1 - 0.001)
        self.assertAlmostEqual(nav[3]["nav"], expected_exit_nav, places=9)
        self.assertAlmostEqual(trades[0]["net_return_pct"],
                               (expected_exit_nav - 1) * 100, places=6)
        self.assertGreater(trades[0]["cost_drag_pct"], 0)

    def test_10_pit_0430_collision_out_of_order_and_share_capital_isolation(self):
        rows = [
            dict(known=20250430, report_date=20250331, avail_date=20250430,
                 f242=60000.0, f239=100.0, f264=50.0),
            dict(known=20250520, report_date=20241231, avail_date=20250430,
                 f242=90000.0, f239=100.0, f264=50.0),
        ]
        fin = pit_fin_arrays(np.array([20250505, 20250525]), rows)
        self.assertEqual(fin["holders"][0], 60000.0)
        self.assertEqual(fin["report_date"][0], 20250331)
        self.assertEqual(fin["holders"][1], 60000.0)
        self.assertEqual(fin["report_date"][1], 20250331)

    def test_bootstrap_is_deterministic_and_low_sample_flag(self):
        r = np.array([0.01, -0.02, 0.015, 0.005, -0.01, 0.02, 0.0, -0.005])
        a = block_bootstrap_ci(r, block_length=2, resamples=100, seed=7)
        b = block_bootstrap_ci(r, block_length=2, resamples=100, seed=7)
        self.assertEqual(a, b)
        self.assertLessEqual(a["mean_daily_pct_ci"][0], a["mean_daily_pct_ci"][1])
        trades = [sig(20260101, "a")]
        agg = aggregate_group(trades, [], dict(total_return_pct=0.0, daily_returns={}),
                              5)
        self.assertTrue(agg["low_sample"])
        self.assertIn("样本不足", agg["statistical_note"])


if __name__ == "__main__":
    unittest.main()
