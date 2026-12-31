"""R8 Stage 2: 500/1000-day rolling walk-forward validation on read-only historical DB.

Uses the existing R7 research modules read-only (no strategy/indicator code copied).
If resource gate (>=10 GiB available and no other heavy backtest) is not met,
records the planned folds and pauses heavy execution as 未测试.
"""
import copy
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from r8_common import (DB_PATH, EVID, R6_ACC, R8_VERSION, ROOT, now, read_json,
                       resource_snapshot, sha256_file, write_json)

BASE_CONFIG = R6_ACC / "config_r6_20261228.json"
SCHEMES = {
    "wf500": dict(train_days=500, valid_days=120, test_days=120, step_days=120),
    "wf1000": dict(train_days=1000, valid_days=120, test_days=120, step_days=120),
}
SUMMARY_FIELDS = [
    "fold_id", "fold_index", "train_start_rolling", "train_end_rolling",
    "train_rows_rolling", "train_start_expanding", "train_end_expanding",
    "train_rows_expanding", "valid_start", "valid_end", "valid_rows",
    "test_start", "test_end", "test_rows", "test_days_planned",
    "partial_final_fold", "purge_horizon_days", "purge_gap", "variant_key",
    "strategy", "scope", "evaluated", "signals", "filled", "completed_trades",
    "net_mean_pct", "net_median_pct", "nav_total_return_pct", "nav_cagr_pct",
    "nav_maxdd_pct", "sharpe", "cost_total_yuan_sum", "delisting_forced_exits",
    "deferrals", "avg_defer_days", "defer_suspension", "defer_limit_down",
    "test_signal_rows_raw", "test_signal_rows_evaluated", "test_purged_tail_signals",
    "purge_after_sim_dropped", "actual_exit_horizon_max", "insufficient_sample",
]


def write_csv(path, rows, fields):
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows([{k: r.get(k) for k in fields} for r in rows])


def main():
    resource = resource_snapshot()
    base_cfg = read_json(BASE_CONFIG)
    variants = list(base_cfg["walk_forward"]["variants"])
    out = dict(
        generated_at=now(), research_version=R8_VERSION,
        status="HOLD / Research Only",
        design=dict(
            window_schemes={k: dict(v, label=f'{v["train_days"]}日训练/标定滚动窗口')
                            for k, v in SCHEMES.items()},
            rolling_step_days=120, valid_days=120, test_days=120,
            purge_embargo_rule=("horizon=max(holding_days=20,purge_days=20,holding_days+max_defer_days=40)=40日；"
                                "fold内 train_end 与 valid_start、valid_end 与 test_start 各隔离40交易日；"
                                "测试窗尾部预留40交易日避免退出跨折"),
            overlap_declaration=("同一scheme相邻fold的训练/验证窗口随时间滚动存在重叠（滚动窗口固有）；"
                                 "相邻测试窗口要求严格不重叠；不同scheme分别独立报告，不合并样本数"),
            boundary_suspension_handling=("沿用R7 research/backtest/portfolio.py：停牌/无K线顺延、跌停无法卖出顺延、"
                                          "涨跌停钳制、测试窗边界待退出剔除；分窗口记录defer_suspension/defer_limit_down/purge_after_sim_dropped"),
            cost_assumption=("基准成本：佣金买0.05%/卖0.05%，过户费0.001%双向，卖方印花税历史分段(2023-08-28前0.10%/后0.05%)，"
                             "单边滑点10bp；不将零成本视为真实可行；详细成本敏感性见R7证据与R8边界审计"),
            no_lookahead_rule="窗口内仅使用截至决策时点可见数据与已生效规则；生产参数冻结，无训练期拟合/标准化",
            resource_gate_rule="available_gib>=10.0 且无其他重回测，单机串行执行",
        ),
        resource_at_start=resource,
        variants=variants,
        xg3_strategy=dict(
            strategy="XG3", evidence_state="未测试",
            reason=("历史仅20261218单期固定50只名单；多期重放需逐周历史两融/时点ST/历史股本，当前库缺失；"
                    "R6/R7均标insufficient_sample，禁止用单期或代理期冒充多期走步"),
        ),
        pit_degradation=dict(
            gate_status="FAIL_CLOSED_HOLD", qualification_state="未知",
            affected_strategies=variants, affected_indicators=["I01", "I04"],
            detail="历史ST/两融/流通股本失败关闭；所有策略走步结果不得标注无偏差真实样本外通过",
        ),
    )

    # planned folds from read-only calendar (lightweight; works even when heavy paused)
    from research.backtest.config import load_config
    from research.backtest.data import connect_ro, load_calendar
    from research.backtest.walkforward import build_walk_forward_folds
    con = connect_ro(DB_PATH)
    try:
        calendar = load_calendar(con, start=int(base_cfg["lookback_start"]),
                                 end=int(base_cfg["asof"]))
    finally:
        con.close()
    planned = {}
    for name, params in SCHEMES.items():
        cfg = copy.deepcopy(base_cfg)
        cfg["walk_forward"].update(params)
        cfg["walk_forward"]["modes"] = ["rolling"]
        cfg["walk_forward"]["max_folds_per_mode"] = None
        folds = build_walk_forward_folds(calendar, cfg)
        planned[name] = dict(
            fold_count=len(folds),
            first_test_start=folds[0]["test_start"] if folds else None,
            last_test_end=folds[-1]["test_end"] if folds else None,
            total_test_days=sum(int(f["test_rows"]) for f in folds),
            partial_final_folds=sum(1 for f in folds if f["partial_final_fold"]),
            test_windows_non_overlapping=all(
                folds[i]["test_end"] < folds[i + 1]["test_start"]
                for i in range(len(folds) - 1)),
            folds=folds,
        )
    out["planned_folds"] = planned

    if not resource["heavy_gate_pass_10gib"]:
        out.update(
            execution=dict(status="PAUSED_RESOURCE_GATE", executed=False,
                           evidence_state="未测试",
                           reason=("available_gib<10.0 或有其他重回测"
                                   f" (available={resource['available_gib']}, "
                                   f"other_heavy={len(resource['other_heavy_backtests'])})"),
                           note="已生成500/1000日切分参数、计划窗口与延期说明；真实库策略回测未执行"),
        )
        write_json(EVID / "walkforward_strategy_validation.json", out)
        write_json(EVID / "walkforward_strategy_status.json", dict(
            generated_at=now(), status="PAUSED_RESOURCE_GATE", resource=resource,
            planned_fold_counts={k: v["fold_count"] for k, v in planned.items()},
            action="暂停重任务并保留阶段证据"))
        print("PAUSED_RESOURCE_GATE:", out["execution"]["reason"])
        print("Planned folds:", {k: (v["fold_count"], v["first_test_start"], v["last_test_end"]) for k, v in planned.items()})
        return 0

    # ---------- heavy execution (only when resource gate passes) ----------
    from research.backtest.runner import scan_all
    from research.backtest.walkforward import evaluate_walk_forward
    cfg_scan = copy.deepcopy(base_cfg)
    cfg_scan["run_xg3_fixed"] = False
    cfg_scan["run_indicator_audit"] = False
    t0 = now()
    scan = scan_all(DB_PATH, cfg_scan, sample_symbols=set(), progress=False)
    out["execution"] = dict(
        status="EXECUTED", executed=True, evidence_state="真实",
        qualification_state="未知", claim_status="FAIL_CLOSED_EVIDENCE_GAP_BLOCKED",
        started_at=t0, finished_at=now(), scan_signals=len(scan.get("signals", [])),
        kept_stock_data=len(scan.get("stock_map", {})),
    )
    scheme_results = {}
    for name, params in SCHEMES.items():
        cfg = copy.deepcopy(base_cfg)
        cfg["walk_forward"].update(params)
        cfg["walk_forward"]["modes"] = ["rolling"]
        cfg["walk_forward"]["max_folds_per_mode"] = None
        rows, fold_rows = evaluate_walk_forward(scan, cfg, progress=False)
        write_csv(EVID / f"walkforward_{name}_folds.csv", fold_rows,
                  list(fold_rows[0].keys()) if fold_rows else [])
        write_csv(EVID / f"walkforward_{name}_summary.csv", rows, SUMMARY_FIELDS)
        eval_rows = [r for r in rows if str(r.get("evaluated")).lower() == "true"]
        by_variant = {}
        for r in rows:
            v = r["variant_key"]
            item = by_variant.setdefault(v, dict(rows=0, evaluated=0, completed=0,
                                                  nav_values=[], net_values=[],
                                                  insufficient=0, deferrals=0,
                                                  purged_tail=0, raw_signals=0,
                                                  evaluated_signals=0))
            item["rows"] += 1
            if str(r.get("evaluated")).lower() == "true":
                item["evaluated"] += 1
                if r.get("nav_total_return_pct") is not None:
                    item["nav_values"].append(float(r["nav_total_return_pct"]))
                if r.get("net_mean_pct") is not None:
                    item["net_values"].append(float(r["net_mean_pct"]))
                item["completed"] += int(float(r.get("completed_trades") or 0))
                item["deferrals"] += int(float(r.get("deferrals") or 0))
            if r.get("insufficient_sample"):
                item["insufficient"] += 1
            item["purged_tail"] += int(float(r.get("test_purged_tail_signals") or 0))
            item["raw_signals"] += int(float(r.get("test_signal_rows_raw") or 0))
            item["evaluated_signals"] += int(float(r.get("test_signal_rows_evaluated") or 0))
        variant_summary = {}
        for v, it in sorted(by_variant.items()):
            variant_summary[v] = dict(
                rows=it["rows"], evaluated_folds=it["evaluated"],
                insufficient_sample_rows=it["insufficient"],
                completed_trades_sum=it["completed"],
                net_mean_pct_median=round(sorted(it["net_values"])[len(it["net_values"]) // 2], 4) if it["net_values"] else None,
                nav_return_pct_median=round(sorted(it["nav_values"])[len(it["nav_values"]) // 2], 4) if it["nav_values"] else None,
                nav_return_pct_min=round(min(it["nav_values"]), 4) if it["nav_values"] else None,
                nav_return_pct_max=round(max(it["nav_values"]), 4) if it["nav_values"] else None,
                deferrals_sum=it["deferrals"],
                test_signals_raw=it["raw_signals"],
                test_signals_evaluated=it["evaluated_signals"],
                test_purged_tail=it["purged_tail"],
                signal_coverage_pct=(round(100.0 * it["evaluated_signals"] / it["raw_signals"], 2)
                                     if it["raw_signals"] else None),
                evidence_state="真实", qualification_state="未知",
                claim_status="FAIL_CLOSED_EVIDENCE_GAP_BLOCKED",
            )
        scheme_results[name] = dict(
            params=params, fold_count=len(fold_rows), rows=len(rows),
            evaluated_rows=len(eval_rows),
            test_windows_non_overlapping=planned[name]["test_windows_non_overlapping"],
            fold_rows=fold_rows, variant_summary=variant_summary,
            evidence_state="真实", qualification_state="未知",
            claim_status="FAIL_CLOSED_EVIDENCE_GAP_BLOCKED",
        )
    out["results"] = scheme_results
    out["execution"]["finished_at"] = now()
    write_json(EVID / "walkforward_strategy_validation.json", out)
    print("Walk-forward executed:", {k: (v["fold_count"], v["evaluated_rows"]) for k, v in scheme_results.items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
