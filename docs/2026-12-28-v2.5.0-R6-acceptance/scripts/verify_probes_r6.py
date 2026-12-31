"""Reproduce R5 forensic Probes A-D against R6 code and record before/after."""
import csv
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ACCEPT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "research" / "backtest"))
sys.path.insert(0, str(ROOT / "research" / "weekly" / "screen" / "mainboard"))
sys.path.insert(0, str(ROOT))

import simulate as mainboard_simulate  # noqa: E402
from test_r3_fixes import COST_GROSS, make_sd, sig  # noqa: E402
from research.backtest.portfolio import _buy_fill, _sell_fill, run_portfolio  # noqa: E402

COST_20BP = {"use_fee_rule_table": True, "buy_commission_pct": 0.05,
             "sell_commission_pct": 0.05, "slippage_one_way_bps": 20.0}


def probe_a():
    buy = _buy_fill(1.0, 10.99, COST_20BP, 20260102, None, limit_up_yuan=11.00)
    sell = _sell_fill(100.0, 9.01, COST_20BP, 20260103, None, limit_down_yuan=9.00)
    return dict(
        prev_close_yuan=10.0, limit_up_yuan=11.0, open_raw_yuan=10.99,
        exec_price_buy_with_20bp_slip=round(buy["exec_price"], 6),
        exceeds_legal_limit_up=bool(buy["exec_price"] > 11.0 + 1e-12),
        buy_slippage_clamped=bool(buy["slippage_clamped_to_limit"]),
        sell_base_yuan=9.01, limit_down_yuan=9.0,
        exec_price_sell_with_20bp_slip=round(sell["exec_price"], 6),
        below_legal_limit_down=bool(sell["exec_price"] < 9.0 - 1e-12),
        sell_slippage_clamped=bool(sell["slippage_clamped_to_limit"]),
        fixed=bool(buy["exec_price"] <= 11.0 + 1e-12 and sell["exec_price"] >= 9.0 - 1e-12),
    )


def probe_b():
    cal = [20260101, 20260102, 20260103, 20260104]
    sd = make_sd("sh600001", cal, [10.0, 11.0, 9.90, 10.00],
                 opens=[10.0, 9.00, 9.90, 10.00],
                 raw_opens=[1000, 900, 990, 1000],
                 raw_closes=[1000, 1100, 990, 1000],
                 raw_lows=[1000, 900, 990, 990],
                 refs=[1000, 1000, 1100, 990])
    trades, _ = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                              cal, cal[0], cal[-1], COST_GROSS, capacity=1,
                              holding_days=2, take_profit_pct=10.0)
    tr = trades[0]
    bars = {
        cal[0]: (1000.0, 1100.0, 1100.0, 1000, 1100, 900, 1000, 900.0),
        cal[1]: (900.0, 900.0, 900.0, 900, 900, 900, 1000, 900.0),
        cal[2]: (990.0, 990.0, 990.0, 990, 990, 990, 1100, 990.0),
        cal[3]: (950.0, 960.0, 950.0, 950, 950, 940, 990, 940.0),
    }
    state, day, _ = mainboard_simulate.outcome(bars, cal[:3], 10, cost=0.0)
    return dict(
        status=tr["status"], exit_date=tr["exit_date"],
        exit_price_raw=tr["exit_price_raw"],
        sold_on_sealed_limit_down=bool(tr["status"] == "止盈" and tr["exit_date"] == cal[2]),
        defer_limit_down=tr.get("defer_limit_down"),
        simulate_state_on_sealed_day=state,
        simulate_exit_day=day,
        fixed=bool(tr["status"] != "止盈" and tr["exit_date"] == cal[3]
                   and state != "止盈"),
    )


def probe_c():
    cal = [20260101 + i for i in range(6)]
    sd = make_sd("sh600001", cal,
                 [10.0, 10.0, 9.0, 5.0, 5.0, 5.0],
                 opens=[10.0, 10.0, 9.0, 5.0, 5.0, 5.0],
                 raw_opens=[1000, 1000, 900, 500, 500, 500],
                 raw_closes=[1000, 1000, 900, 500, 500, 500],
                 raw_lows=[995, 995, 895, 495, 495, 495],
                 refs=[1000, 1000, 900, 500, 500, 500])
    sd.ca_events = {2: [(1.4, -1.344), (1.0, 10.0)], 3: [(2.0, 0.0)],
                    4: [(1.0, 1.0)]}
    trades, _ = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                              cal, cal[0], cal[-1], COST_GROSS, capacity=1,
                              holding_days=5, initial_capital=1000.0)
    tr = trades[0]
    return dict(
        rights_skipped=tr["rights_skipped"],
        dividends_yuan_received=tr["dividends_yuan"],
        expected_dividend_yuan=1200.0,
        later_dividend_dropped_bug=bool(tr["dividends_yuan"] < 1200.0 - 1e-9),
        exit_shares=tr["exit_shares"],
        corporate_action_events=tr["corporate_action_events"],
        fixed=bool(tr["rights_skipped"] and abs(tr["dividends_yuan"] - 1200.0) < 1e-6),
    )


def probe_d():
    cal = [20240102, 20240103, 20240104, 20240105, 20240108, 20240109]
    sd = make_sd("sh600001", cal[:3], [10.0, 10.0, 8.0],
                 opens=[10.0, 10.0, 8.0],
                 raw_opens=[1000, 1000, 800], raw_closes=[1000, 1000, 800],
                 raw_lows=[1000, 1000, 800],
                 refs=[1000, 1000, 800], status="delisted")
    out = {}
    for rate in (1.0, 0.5, 0.0):
        trades, nav = run_portfolio([sig(cal[0], "sh600001")], {"sh600001": sd},
                                    cal, cal[0], cal[-1], COST_GROSS, capacity=1,
                                    holding_days=3, delisting_recovery_rate=rate)
        tr = trades[0]
        by_date = {r["date"]: r for r in nav}
        out[f"recovery_{rate}"] = dict(
            status=tr["status"], exit_date=tr["exit_date"],
            last_trade_date=tr["last_trade_date"],
            exit_price_date=tr["exit_price_date"],
            nav_cash_settlement_date=20240105,
            nav_0104_position_value=by_date[20240104]["position_value"],
            nav_0105_cash=by_date[20240105]["cash"],
            net_return_pct=round(tr["net_return_pct"], 6),
            delisting_recovery_rate=tr.get("delisting_recovery_rate"),
        )
    base = out["recovery_1.0"]
    out.update(dict(
        status=base["status"],
        reported_exit_date=base["exit_date"],
        actual_nav_cash_arrival_date=base["nav_cash_settlement_date"],
        date_mismatch_bug=bool(base["exit_date"] != base["nav_cash_settlement_date"]),
        recovery_pct_assumed=100.0,
        fixed=bool(base["exit_date"] == base["nav_cash_settlement_date"]
                   and base["last_trade_date"] == 20240104
                   and out["recovery_0.5"]["net_return_pct"] == -60.0
                   and out["recovery_0.0"]["net_return_pct"] == -100.0),
    ))
    return out


def xg3_real_stats():
    out = {}
    for asof in (20261225, 20261228):
        p = ACCEPT / "runs" / f"real_{asof}" / "trade_cost_breakdown_xg3.csv"
        if not p.exists():
            continue
        with p.open(encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        filled = [r for r in rows if r.get("entry_shares") not in (None, "", "0", "0.0")]
        frac = 0
        below5 = 0
        for r in filled:
            try:
                sh = float(r["entry_shares"])
                if abs(sh - round(sh)) > 1e-9:
                    frac += 1
            except Exception:
                pass
            try:
                if float(r["buy_commission_yuan"]) < 5.0 - 1e-9:
                    below5 += 1
            except Exception:
                pass
        by_cap = {}
        for r in rows:
            cap = r.get("capital_yuan")
            slot = by_cap.setdefault(cap, dict(rows=0, filled=0, lot_rejects=0))
            slot["rows"] += 1
            if r.get("entry_shares") not in (None, "", "0", "0.0"):
                slot["filled"] += 1
            if r.get("reason") == "insufficient_cash_min_lot":
                slot["lot_rejects"] += 1
        out[f"asof_{asof}"] = dict(
            rows=len(rows), filled=len(filled),
            fractional_shares_count=frac,
            buy_commission_below_5_count=below5,
            by_capital=by_cap,
            integer_lot_only=bool(frac == 0),
            min_commission_floor_applied=bool(below5 == 0 and filled),
        )
    return out


def main():
    before = json.loads((ROOT / "docs" / "2026-12-28-v2.5.0-R5-review-and-R6-plan" / "evidence" /
                        "r5_forensic_probes.json").read_text(encoding="utf-8"))
    after = dict(
        generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        probe_A_slippage_vs_limit_up=probe_a(),
        probe_B_take_profit_on_sealed_limit_down=probe_b(),
        probe_C_rights_skipped_drops_later_dividend=probe_c(),
        probe_D_delisting_date_vs_cash_arrival=probe_d(),
        xg3_real_account_breakdown=xg3_real_stats(),
    )
    after["all_fixed"] = bool(
        after["probe_A_slippage_vs_limit_up"]["fixed"]
        and after["probe_B_take_profit_on_sealed_limit_down"]["fixed"]
        and after["probe_C_rights_skipped_drops_later_dividend"]["fixed"]
        and after["probe_D_delisting_date_vs_cash_arrival"]["fixed"])
    out = dict(
        generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        before_r5_forensic_probes={k: before.get(k) for k in (
            "probe_A_slippage_vs_limit_up", "probe_B_take_profit_on_sealed_limit_down",
            "probe_C_rights_skipped_drops_later_dividend",
            "probe_D_delisting_date_vs_cash_arrival", "xg3_fractional_shares_count",
            "xg3_buy_comm_below_5_count")},
        after_r6=after,
    )
    (ACCEPT / "probes_r6.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if after["all_fixed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
