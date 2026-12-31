"""Summarize R5 -> R6 key metric differences from real 20261225 runs.

Pass the historical R5 real-run directory via ``--r5-dir`` (it is removed
after R6 cleanup; the comparison result is archived in JSON).
"""
import argparse
import csv
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ACCEPT = Path(__file__).resolve().parents[1]
R6_DIR = ACCEPT / "runs" / "real_20261225"


def read_csv(path):
    with Path(path).open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def fnum(v):
    if v in (None, "", "None"):
        return None
    try:
        return float(v)
    except ValueError:
        return v


def pick_summary(rows, variant, window="full_2016_2026", cost="baseline", regime="all"):
    for r in rows:
        if (r.get("variant_key") == variant and r.get("window") == window
                and r.get("cost_scenario") == cost and r.get("regime") == regime):
            return r
    return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--r5-dir", type=Path, required=True)
    args = ap.parse_args()
    R5_DIR = args.r5_dir
    variants = ["XG1_legacy", "XG1_main", "XG1_price_only_all", "XG1_price_only_active",
                "XG2_legacy", "XG2_main", "XG2_price_only_all", "XG2_price_only_active",
                "XG4_legacy", "XG4_main", "XG4_price_only_all", "XG4_price_only_active"]
    fields = ["signals", "filled", "completed_trades", "net_mean_pct", "nav_total_return_pct",
              "nav_cagr_pct", "sharpe", "nav_maxdd_pct", "delisting_forced_exits",
              "delisted_completed", "cost_total_yuan_sum", "bootstrap_mean_block_length",
              "bootstrap_nav_cagr_ci_low", "bootstrap_nav_cagr_ci_high",
              "bootstrap_nav_cum_ci_low", "bootstrap_nav_cum_ci_high"]
    r5_rows = read_csv(R5_DIR / "summary_by_strategy_scope_window_cost_regime.csv")
    r6_rows = read_csv(R6_DIR / "summary_by_strategy_scope_window_cost_regime.csv")
    comp = {}
    for v in variants:
        a = pick_summary(r5_rows, v)
        b = pick_summary(r6_rows, v)
        comp[v] = {f: {"r5": fnum(a.get(f)), "r6": fnum(b.get(f))} for f in fields}
    # XG3 breakdown stats
    def breakdown_stats(path):
        rows = read_csv(path)
        filled = [r for r in rows if r.get("entry_shares") not in (None, "", "0", "0.0")]
        frac = 0
        below5 = 0
        for r in filled:
            sh = fnum(r.get("entry_shares"))
            if sh is not None and abs(sh - round(sh)) > 1e-9:
                frac += 1
            c = fnum(r.get("buy_commission_yuan"))
            if c is not None and c < 5.0 - 1e-9:
                below5 += 1
        return dict(rows=len(rows), filled=len(filled),
                    fractional_shares_count=frac,
                    buy_commission_below_5_count=below5)
    r5_xg3 = breakdown_stats(R5_DIR / "trade_cost_breakdown_xg3.csv")
    r6_xg3 = breakdown_stats(R6_DIR / "trade_cost_breakdown_xg3.csv")
    # walk forward coverage
    folds = read_csv(R6_DIR / "walk_forward_folds.csv")
    wf_rows = read_csv(R6_DIR / "walk_forward_summary.csv")
    wf = dict(
        fold_count=len(folds),
        first_test_start=folds[0]["test_start"] if folds else None,
        max_test_end=max((int(f["test_end"]) for f in folds), default=None),
        min_test_start=min((int(f["test_start"]) for f in folds), default=None),
        partial_final_folds=sum(1 for f in folds if f.get("partial_final_fold") == "True"),
        train_rows_rolling_set=sorted({f["train_rows_rolling"] for f in folds}),
        train_rows_expanding_first=folds[0]["train_rows_expanding"] if folds else None,
        train_rows_expanding_last=folds[-1]["train_rows_expanding"] if folds else None,
        summary_rows=len(wf_rows),
        modes=sorted({f.get("mode") for f in folds}),
    )
    annual = read_csv(R6_DIR / "annual_performance.csv")
    annual_years = sorted({int(r["year"]) for r in annual})
    funnel = json.loads((R6_DIR / "delisted_filter_funnel_summary.json").read_text(encoding="utf-8"))
    mt = read_csv(R6_DIR / "multiple_testing_summary.csv")
    mt_summary = dict(
        rows=len(mt),
        n_trials=sorted({r["n_trials"] for r in mt}),
        holm_reject_count=sum(1 for r in mt if r.get("holm_reject_alpha_005") == "True"),
        dsr_exceed_095_count=sum(1 for r in mt if r.get("dsr_exceeds_095") == "True"),
        top_dsr=sorted([(float(r["dsr_probability"]), r["variant_key"]) for r in mt
                        if r.get("dsr_probability") not in (None, "")], reverse=True)[:5],
        holm_significant=[r["variant_key"] for r in mt if r.get("holm_reject_alpha_005") == "True"],
    )
    real_cap = read_csv(R6_DIR / "real_capital_scenarios.csv")
    real_cap_summary = {}
    for r in real_cap:
        key = f"{r['variant_key']}|{int(float(r['capital_yuan']))}"
        real_cap_summary[key] = dict(filled=r.get("filled"), signals=r.get("signals"),
                                     completed=r.get("completed_trades"),
                                     net_mean_pct=fnum(r.get("net_mean_pct")),
                                     nav_total_return_pct=fnum(r.get("nav_total_return_pct")),
                                     lot_rejections=fnum(r.get("lot_rejections")),
                                     integer_lot_only=r.get("integer_lot_only"))
    xg3_cap = read_csv(R6_DIR / "xg3_capital_scenarios.csv")
    xg3_cap_summary = [dict(capital=float(r["capital_yuan"]),
                            take_profit_pct=float(r["take_profit_pct"]),
                            signals=r.get("signals"), filled=r.get("filled"),
                            unfilled=r.get("unfilled"),
                            unfilled_reasons=r.get("unfilled_reasons"),
                            completed=r.get("completed_trades"),
                            net_mean_pct=fnum(r.get("net_mean_pct")),
                            integer_lot_only=r.get("integer_lot_only"))
                       for r in xg3_cap]
    recov = read_csv(R6_DIR / "delisting_recovery_sensitivity.csv")
    recov_summary = {}
    for r in recov:
        recov_summary.setdefault(r["variant_key"], {})[r["delisting_recovery_rate"]] = dict(
            delisting_forced_exits=r.get("delisting_forced_exits"),
            delisted_completed=r.get("delisted_completed"),
            delisted_net_mean_pct=fnum(r.get("delisted_net_mean_pct")),
            net_mean_pct=fnum(r.get("net_mean_pct")),
            nav_total_return_pct=fnum(r.get("nav_total_return_pct")),
            sharpe=fnum(r.get("sharpe")),
        )
    bs = read_csv(R6_DIR / "bootstrap_block_length_sensitivity.csv")
    bs_summary = {}
    for r in bs:
        key = f"{r['variant_key']}|{r['regime']}"
        bs_summary.setdefault(key, []).append(dict(
            block_length=int(float(r["block_length"])), rule=r["block_length_rule"],
            ppw_stationary=fnum(r["ppw_stationary"]),
            cagr_ci=[fnum(r["cagr_pct_ci_low"]), fnum(r["cagr_pct_ci_high"])],
            cum_ci=[fnum(r["cumulative_pct_ci_low"]), fnum(r["cumulative_pct_ci_high"])],
        ))
    out = dict(
        generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        summary_full_2016_2026_baseline_all=comp,
        xg3_breakdown=dict(r5=r5_xg3, r6=r6_xg3),
        walk_forward=wf,
        annual_years=annual_years,
        annual_rows=len(annual),
        delisted_filter_funnel=funnel,
        multiple_testing=mt_summary,
        real_capital_scenarios=real_cap_summary,
        xg3_capital_scenarios=xg3_cap_summary,
        delisting_recovery_sensitivity=recov_summary,
        bootstrap_block_length_sensitivity=bs_summary,
    )
    (ACCEPT / "r5_r6_metrics_comparison_r6.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(dict(generated_at=out["generated_at"], xg3_breakdown=out["xg3_breakdown"],
                          walk_forward=wf, multiple_testing=mt_summary),
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
