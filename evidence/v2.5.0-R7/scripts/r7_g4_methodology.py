"""R7 G4: walk-forward isolation, cost/slippage/deferral sensitivity,
trial registry + DSR sensitivity, and non-IID bootstrap analysis.

All data sources are existing read-only R6 patched outputs plus a fixed-seed
synthetic bootstrap method check; no source files or R6 evidence are modified.
"""
import csv
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r7_common import EVID, R6, ROOT, now, read_json, sha256_file, write_json

RUN = R6 / "runs" / "real_20261228_patched"
CONFIG = read_json(R6 / "config_r6_20261228.json")


def load_csv(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def num(v):
    if v in (None, ""):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def write_csv(path, rows, fieldnames=None):
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fields = fieldnames or list(rows[0].keys())
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


# ----------------------------- T08 -----------------------------
def audit_walk_forward():
    folds = load_csv(RUN / "walk_forward_folds.csv")
    summary = load_csv(RUN / "walk_forward_summary.csv")
    issues = []
    fold_checks = []
    prev_test_end = None
    for f in folds:
        tr_end = int(f["train_end"])
        v_s, v_e = int(f["valid_start"]), int(f["valid_end"])
        t_s, t_e = int(f["test_start"]), int(f["test_end"])
        checks = dict(
            fold_id=f["fold_id"],
            train_end_lt_valid_start=tr_end < v_s,
            valid_end_lt_test_start=v_e < t_s,
            purge_gap_1=int(f["purge_gap_1"]),
            purge_gap_2=int(f["purge_gap_2"]),
            purge_horizon=int(f["purge_horizon_days"]),
            purge_gap_1_ge_horizon=int(f["purge_gap_1"]) >= int(f["purge_horizon_days"]),
            purge_gap_2_ge_horizon=int(f["purge_gap_2"]) >= int(f["purge_horizon_days"]),
            non_overlapping_with_previous=(prev_test_end is None or t_s > prev_test_end),
            test_rows=int(f["test_rows"]),
            test_days_planned=int(f["test_days_planned"]),
            partial_final_fold=f["partial_final_fold"].lower() == "true",
            purge_horizon_matches_config=(int(f["purge_horizon_days"]) == max(
                int(CONFIG["holding_days"]), int(CONFIG["purge_days"]),
                int(CONFIG["holding_days"]) + int(CONFIG["max_defer_days"]))),
            train_rows_rolling=int(f["train_rows_rolling"]),
            train_rows_expanding=int(f["train_rows_expanding"]),
            train_rows_expanding_ge_rolling=int(f["train_rows_expanding"]) >= int(f["train_rows_rolling"]),
            sample_blind_status=f["sample_blind_status"],
        )
        for k, v in checks.items():
            if k == "partial_final_fold":
                continue  # informational: false on all full folds, true only on the tail fold
            if isinstance(v, bool) and not v:
                issues.append(dict(fold_id=f["fold_id"], check=k, value=v))
        fold_checks.append(checks)
        prev_test_end = t_e
    # summary row consistency
    fold_map = {f["fold_id"]: f for f in folds}
    variant_set = sorted({r["variant_key"] for r in summary})
    modes = sorted({r["mode"] for r in summary})
    summary_issues = []
    evaluated_rows = 0
    max_actual_exit_horizon = None
    for r in summary:
        fid = r["fold_id"]
        f = fold_map.get(fid)
        if f is None:
            summary_issues.append(dict(fold=fid, issue="fold_missing"))
            continue
        raw = int(r["test_signal_rows_raw"] or 0)
        ev = int(r["test_signal_rows_evaluated"] or 0)
        tail = int(r["test_purged_tail_signals"] or 0)
        if raw != ev + tail:
            summary_issues.append(dict(fold=fid, variant=r["variant_key"],
                                       issue="raw_ne_evaluated_plus_tail",
                                       raw=raw, evaluated=ev, tail=tail))
        if ev > raw:
            summary_issues.append(dict(fold=fid, variant=r["variant_key"],
                                       issue="evaluated_gt_raw", raw=raw, evaluated=ev))
        if r.get("evaluated", "").lower() == "true":
            evaluated_rows += 1
            h = num(r.get("actual_exit_horizon_max"))
            if h is not None and (max_actual_exit_horizon is None or h > max_actual_exit_horizon):
                max_actual_exit_horizon = h
            if h is not None and h > int(f["purge_horizon_days"]):
                summary_issues.append(dict(fold=fid, variant=r["variant_key"],
                                           issue="actual_exit_horizon_gt_purge_horizon",
                                           horizon=h, purge=int(f["purge_horizon_days"])))
        # train rows must be true lengths
        if r["train_rows_rolling"] != f["train_rows_rolling"] or r["train_rows_expanding"] != f["train_rows_expanding"]:
            summary_issues.append(dict(fold=fid, variant=r["variant_key"],
                                       issue="train_rows_mismatch_fold_table"))
    # parameter fitting / train-only estimation: frozen parameters, no fit
    return dict(
        fold_count=len(folds),
        first_test_start=min(f["test_start"] for f in folds) if folds else None,
        last_test_end=max(f["test_end"] for f in folds) if folds else None,
        partial_final_folds=sum(1 for f in folds if f["partial_final_fold"].lower() == "true"),
        purge_horizon_days=sorted({int(f["purge_horizon_days"]) for f in folds}),
        summary_rows=len(summary), summary_variants=variant_set,
        summary_variants_count=len(variant_set),
        summary_modes=modes,
        evaluated_summary_rows=evaluated_rows,
        max_actual_exit_horizon_days=max_actual_exit_horizon,
        fold_checks=fold_checks,
        boundary_issues=issues,
        summary_consistency_issues=summary_issues[:50],
        boundary_audit_pass=not issues,
        summary_consistency_pass=not summary_issues,
        train_only_parameter_estimation=dict(
            status="not_applicable_frozen_parameters",
            detail=("R6 walkforward.py 注释与实现表明生产参数冻结，无训练窗拟合/标准化；"
                    "因此不存在训练期估计参数泄漏，但也未执行“每窗训练期重新估计参数”的检验"),
            parameter_grid_search="not_performed_prohibited (experiment_registry PARAM-GRID-SEARCH)",
        ),
        sample_blind_status="viewed_non_blind",
        sample_blind_note="全部历史窗口均已检视，非盲样本外；仅 post_20261228 为预注册未来留出",
        all_ok=not issues and not summary_issues,
    )


# ----------------------------- T09 -----------------------------
def approx_roundtrip_cost_pct(cost):
    """Transparent approximate roundtrip cost proxy in percent for scenario ordering."""
    def g(key, default=0.0):
        v = cost.get(key, default)
        try:
            return float(v)
        except (TypeError, ValueError):
            return default
    return round(
        g("buy_commission_pct") + g("sell_commission_pct")
        + g("buy_transfer_fee_pct") + g("sell_transfer_fee_pct")
        + g("sell_stamp_duty_post_pct")
        + 2.0 * g("slippage_one_way_bps") / 100.0, 4)


def audit_cost_sensitivity():
    summary = load_csv(RUN / "summary_by_strategy_scope_window_cost_regime.csv")
    variants = ["XG1_legacy", "XG1_main", "XG2_legacy", "XG2_main",
                "XG4_legacy", "XG4_main", "XG1_price_only_all", "XG1_price_only_active"]
    scenarios = CONFIG["cost_scenarios"]
    rows = []
    for v in variants:
        for r in summary:
            if (r.get("variant_key") == v and r.get("window") == "full_2016_2026"
                    and r.get("regime") == "all" and str(r.get("capacity")) == "5"
                    and r.get("limit_policy") == "optimistic"):
                cname = r.get("cost_scenario")
                c = scenarios.get(cname, {})
                rows.append(dict(
                    variant_key=v, cost_scenario=cname, cost_label=c.get("label"),
                    approx_roundtrip_cost_pct=approx_roundtrip_cost_pct(c),
                    nav_total_return_pct=num(r.get("nav_total_return_pct")),
                    nav_cagr_pct=num(r.get("nav_cagr_pct")),
                    net_mean_pct=num(r.get("net_mean_pct")),
                    sharpe=num(r.get("sharpe")),
                    completed_trades=num(r.get("completed_trades")),
                    cost_total_yuan_sum=num(r.get("cost_total_yuan_sum")),
                    signals=num(r.get("signals")),
                ))
    rows.sort(key=lambda x: (x["variant_key"], x["approx_roundtrip_cost_pct"]))
    write_csv(EVID / "g4_cost_sensitivity.csv", rows)

    # monotonicity and breakeven per variant (along ascending cost proxy)
    curve = {}
    for v in variants:
        vr = [x for x in rows if x["variant_key"] == v]
        vr.sort(key=lambda x: x["approx_roundtrip_cost_pct"])
        navs = [x["nav_total_return_pct"] for x in vr]
        nets = [x["net_mean_pct"] for x in vr]
        non_mono = []
        for i in range(1, len(vr)):
            if navs[i] is not None and navs[i - 1] is not None and navs[i] > navs[i - 1] + 1e-9:
                non_mono.append(dict(cost_from=vr[i - 1]["cost_scenario"],
                                     cost_to=vr[i]["cost_scenario"],
                                     nav_from=navs[i - 1], nav_to=navs[i]))
        breakeven = None
        for i in range(1, len(vr)):
            if nets[i - 1] is not None and nets[i] is not None and nets[i - 1] > 0 >= nets[i]:
                c0, c1 = vr[i - 1]["approx_roundtrip_cost_pct"], vr[i]["approx_roundtrip_cost_pct"]
                n0, n1 = nets[i - 1], nets[i]
                frac = (n0 - 0.0) / (n0 - n1) if n0 != n1 else 0.0
                breakeven = dict(status="bracketed_interpolated",
                                 between_scenarios=[vr[i - 1]["cost_scenario"], vr[i]["cost_scenario"]],
                                 approx_roundtrip_cost_pct=round(c0 + frac * (c1 - c0), 4),
                                 note="按近似往返成本代理线性插值，非精确盈亏平衡；仅描述性")
                break
        if breakeven is None:
            breakeven = dict(
                status=("not_bracketed_above_max_tested_cost"
                        if nets and nets[0] is not None and nets[0] > 0
                        else "net_mean_not_positive_at_gross_or_never_crosses"),
                note="测试档位内净收益均值未由正转负或全档为负；不宣称盈亏平衡成本",
            )
        curve[v] = dict(
            scenarios=[dict(cost_scenario=x["cost_scenario"],
                            approx_cost_pct=x["approx_roundtrip_cost_pct"],
                            nav_total_return_pct=x["nav_total_return_pct"],
                            net_mean_pct=x["net_mean_pct"],
                            sharpe=x["sharpe"]) for x in vr],
            monotonic_decreasing=not non_mono,
            non_monotonic_steps=non_mono,
            breakeven=breakeven,
        )

    # limit policy / deferral sensitivity
    limit_rows = load_csv(RUN / "limit_policy_sensitivity.csv")
    lim_summary = []
    for r in limit_rows:
        if r.get("window") != "full_2016_2026" or r.get("regime") != "all":
            continue
        if str(r.get("capacity")) != "5" or r.get("cost_scenario") != "baseline":
            continue
        lim_summary.append(dict(
            bound_type=r.get("bound_type"), variant_key=r.get("variant_key"),
            strategy=r.get("strategy"), scope=r.get("scope"),
            signals=r.get("signals"), filled=r.get("filled"),
            completed_trades=r.get("completed_trades"),
            deferrals=r.get("deferrals"), avg_defer_days=r.get("avg_defer_days"),
            defer_suspension=r.get("defer_suspension"), defer_limit_down=r.get("defer_limit_down"),
            purge_dropped=r.get("purge_dropped"),
            purge_after_sim_dropped=r.get("purge_after_sim_dropped"),
            net_mean_pct=num(r.get("net_mean_pct")),
            nav_total_return_pct=num(r.get("nav_total_return_pct")),
            sharpe=num(r.get("sharpe")),
            limit_policy=r.get("limit_policy"),
            historical_st_status=r.get("historical_st_status"),
        ))
    write_csv(EVID / "g4_limit_defer_sensitivity.csv", lim_summary)
    lim_pairs = {}
    for r in lim_summary:
        lim_pairs.setdefault(r["variant_key"], {})[r["bound_type"]] = r
    limit_deltas = []
    for v, p in sorted(lim_pairs.items()):
        a, b = p.get("optimistic_upper"), p.get("conservative_lower")
        if a and b:
            limit_deltas.append(dict(
                variant_key=v,
                optimistic_net_mean_pct=a["net_mean_pct"],
                conservative_net_mean_pct=b["net_mean_pct"],
                delta_net_mean_pct=(round((b["net_mean_pct"] or 0) - (a["net_mean_pct"] or 0), 4)
                                    if a["net_mean_pct"] is not None and b["net_mean_pct"] is not None else None),
                optimistic_nav_pct=a["nav_total_return_pct"],
                conservative_nav_pct=b["nav_total_return_pct"],
                delta_nav_pct=(round((b["nav_total_return_pct"] or 0) - (a["nav_total_return_pct"] or 0), 4)
                               if a["nav_total_return_pct"] is not None and b["nav_total_return_pct"] is not None else None),
                optimistic_deferrals=a["deferrals"], conservative_deferrals=b["deferrals"],
                optimistic_defer_suspension=a["defer_suspension"],
                conservative_defer_suspension=b["defer_suspension"],
                optimistic_defer_limit_down=a["defer_limit_down"],
                conservative_defer_limit_down=b["defer_limit_down"],
            ))
    write_csv(EVID / "g4_limit_policy_deltas.csv", limit_deltas)

    # real capital & min commission summary
    real_cap = load_csv(RUN / "real_capital_scenarios.csv")
    real_cap_rows = []
    for r in real_cap:
        if r.get("window") == "full_2016_2026" and r.get("cost_scenario") == "baseline":
            real_cap_rows.append(dict(
                account_mode=r.get("account_mode"), variant_key=r.get("variant_key"),
                capital_yuan=num(r.get("capital_yuan")), lot_size=r.get("lot_size"),
                min_commission_yuan=r.get("min_commission_yuan"),
                integer_lot_only=r.get("integer_lot_only"),
                lot_rejections=num(r.get("lot_rejections")),
                filled=r.get("filled"), completed_trades=r.get("completed_trades"),
                net_mean_pct=num(r.get("net_mean_pct")),
                nav_total_return_pct=num(r.get("nav_total_return_pct")),
                normalized_net_mean_pct=num(r.get("normalized_net_mean_pct")),
                min_commission_binds=r.get("minimum_commission_binds"),
            ))
    write_csv(EVID / "g4_real_capital_summary.csv", real_cap_rows)

    # latency / timing mode availability check
    timing_status = dict(
        status="NOT_IMPLEMENTED_EVIDENCE_GAP",
        detail=("R6 portfolio.py 固定 T+1 开盘撮合（entry_raw_open），未提供 t+1 均价/收盘入场切换；"
                "limit_policy_sensitivity 提供乐观上界/保守下界与停牌/跌停顺延统计，"
                "但不等于调仓延迟（t+1 开盘/均价/收盘）敏感性扫描"),
        observed_deferral_fields=dict(
            avg_defer_days_values=sorted({x["avg_defer_days"] for x in lim_summary if x["avg_defer_days"]}),
            defer_suspension_total=sum(int(x["defer_suspension"] or 0) for x in lim_summary),
            defer_limit_down_total=sum(int(x["defer_limit_down"] or 0) for x in lim_summary),
        ),
        core_parameter_neighborhood=("未执行参数邻域扰动/网格搜索；R6 experiment_registry 将 PARAM-GRID-SEARCH "
                                     "标记为 not_performed_prohibited（生产门槛冻结）"),
    )
    return dict(
        cost_scenarios=dict(
            scenario_count=len(scenarios),
            approximate_cost_proxy_note=("approx_roundtrip_cost_pct 使用配置中的佣金/过户费/卖方印花税(后段)/两倍单边滑点近似，"
                                         "仅用于档位排序；历史分段印花税与现金流路径使该代理非精确成本"),
            curve=curve,
            rows=len(rows),
        ),
        limit_policy=dict(pair_count=len(limit_deltas), deltas=limit_deltas[:20]),
        real_capital=dict(rows=len(real_cap_rows)),
        timing_and_parameter_sensitivity=timing_status,
        all_ok=bool(rows and lim_summary),
    )


# ----------------------------- T10 -----------------------------
def audit_trial_registry_and_dsr():
    reg = read_json(RUN / "experiment_registry.json")
    mt = load_csv(RUN / "multiple_testing_summary.csv")
    # DSR sensitivity over N assumptions using R6 per-row moments and fixed var_sr
    from statistics import NormalDist
    norm = NormalDist()
    gamma = 0.5772156649015329

    def dsr(sharpe_daily, n_obs, skew, kurt, n_trials, var_sr):
        if None in (sharpe_daily, n_obs, skew, kurt, n_trials, var_sr) or n_obs < 2 or var_sr <= 0:
            return None
        n = float(n_trials)
        emax = ((1.0 - gamma) * norm.inv_cdf(1.0 - 1.0 / n)
                + gamma * norm.inv_cdf(1.0 - 1.0 / (n * math.e)))
        sr0 = math.sqrt(var_sr) * emax
        denom_sq = 1.0 - skew * sharpe_daily + ((kurt - 1.0) / 4.0) * sharpe_daily * sharpe_daily
        if denom_sq <= 0:
            return None
        z = (sharpe_daily - sr0) * math.sqrt(n_obs - 1.0) / math.sqrt(denom_sq)
        return norm.cdf(z)

    n_grid = [25, 50, 100, 200, 500, 1000]
    dsr_rows = []
    for r in mt:
        sd = num(r.get("sharpe_daily"))
        n_obs = num(r.get("n_return_obs"))
        skew = num(r.get("return_skewness"))
        kurt = num(r.get("return_kurtosis"))
        var_sr = num(r.get("variance_daily_sharpe_across_trials"))
        row = dict(variant_key=r.get("variant_key"), sharpe_annualized=num(r.get("sharpe_annualized")),
                   n_return_obs=n_obs, skewness=skew, kurtosis=kurt,
                   variance_daily_sharpe_across_trials=var_sr,
                   r6_reported_dsr_n25=num(r.get("dsr_probability")))
        for n in n_grid:
            row[f"dsr_n{n}"] = (round(dsr(sd, n_obs, skew, kurt, n, var_sr), 6)
                                if sd is not None and var_sr is not None else None)
        dsr_rows.append(row)
    write_csv(EVID / "g4_dsr_sensitivity.csv", dsr_rows)
    diffs_n25 = [abs(r["dsr_n25"] - r["r6_reported_dsr_n25"])
                 for r in dsr_rows
                 if r["dsr_n25"] is not None and r["r6_reported_dsr_n25"] is not None]
    n_summary = []
    for n in n_grid:
        vals = [r[f"dsr_n{n}"] for r in dsr_rows if r[f"dsr_n{n}"] is not None]
        n_summary.append(dict(
            n_trials=n, evaluated=len(vals),
            max_dsr=round(max(vals), 6) if vals else None,
            count_dsr_ge_095=sum(1 for v in vals if v >= 0.95),
            top_variant=max(((r[f"dsr_n{n}"], r["variant_key"]) for r in dsr_rows
                             if r[f"dsr_n{n}"] is not None), default=(None, None))[1],
        ))

    # registry audit
    reg_variants = reg.get("variants", [])
    mt_variants = {r["variant_key"] for r in mt}
    reg_variants_set = {v["variant_key"] for v in reg_variants}
    variant_count = reg.get("variant_count")
    n_trials_values = sorted({r.get("n_trials") for r in mt})
    attempts = reg.get("attempts", [])
    missing_metadata = dict(
        variant_timestamps_present=False,
        variant_result_hashes_present=False,
        historical_r1_r5_trial_counts_complete=False,
        attempts_examples=attempts,
        note=("R6 experiment_registry 记录 25 个预登记变体与历史尝试摘要，但缺逐试验时间戳和结果哈希；"
              "R1–R6 期间全部试验总数无法从登记表确定，真实有效独立试验次数 N 不确定"),
    )
    registry_audit = dict(
        registry_version=reg.get("registry_version"),
        variant_count_declared=variant_count,
        variant_count_actual=len(reg_variants),
        variant_count_matches=variant_count == len(reg_variants),
        mt_rows=len(mt),
        mt_variants_count=len(mt_variants),
        registry_vs_mt_missing=dict(
            in_registry_not_mt=sorted(reg_variants_set - mt_variants),
            in_mt_not_registry=sorted(mt_variants - reg_variants_set),
        ),
        n_trials_values_in_mt=n_trials_values,
        append_only_status="cannot_verify_historical_append_only; R7 registry continues from R6 snapshot",
        missing_metadata=missing_metadata,
    )

    # R7 append-only trial registry (new file, never edits R6 registry)
    r7_trials = [
        dict(trial_id="R7-G0-ENV", timestamp=now(), hypothesis="环境只读与无外联可核验",
             modification_summary="新增证据快照脚本，不修改源码/数据库", data_range="repo+DB metadata",
             result_hash=sha256_file(EVID / "g0_environment.json") if (EVID / "g0_environment.json").exists() else None),
        dict(trial_id="R7-G1-PROVENANCE", timestamp=now(), hypothesis="R6清单哈希可复核且补丁差异可分类",
             modification_summary="只读哈希复核与清单/输出差异审计", data_range="R6 acceptance evidence",
             result_hash=sha256_file(EVID / "g1_provenance_patch_audit.json") if (EVID / "g1_provenance_patch_audit.json").exists() else None),
        dict(trial_id="R7-G2-BASELINE", timestamp=now(), hypothesis="19项测试与10公式基线可复现",
             modification_summary="重跑19项合成测试与10公式矩阵；合成多截断日", data_range="synthetic+formula matrices",
             result_hash=sha256_file(EVID / "g2_baseline_truncation.json") if (EVID / "g2_baseline_truncation.json").exists() else None),
        dict(trial_id="R7-G3-PIT", timestamp=now(), hypothesis="逐日资格覆盖与退市上下界可量化",
             modification_summary="只读统计覆盖率与退市边界", data_range="2016-01-01..2026-12-28 real DB read-only",
             result_hash=sha256_file(EVID / "g3_pit_coverage.json") if (EVID / "g3_pit_coverage.json").exists() else None),
        dict(trial_id="R7-G4-METHOD", timestamp=now(), hypothesis="走步/成本/DSR/非IID自助法边界可复核",
             modification_summary="只读分析R6输出与固定种子合成自助法", data_range="R6 patched outputs + synthetic bootstrap",
             result_hash=None),
    ]
    registry_r7 = dict(
        registry_version="r7-2026-12-29",
        status="Research Only / HOLD",
        append_only_note="新建R7登记表，不修改或删除R6 experiment_registry.json；R6历史条目按只读快照引用",
        r6_registry_snapshot=dict(path=(RUN / "experiment_registry.json").relative_to(ROOT).as_posix(),
                                  sha256=sha256_file(RUN / "experiment_registry.json"),
                                  variant_count=len(reg_variants), attempts=len(attempts)),
        r7_trials=r7_trials,
        known_trial_universe=dict(pre_registered_variants=len(reg_variants),
                                  additional_attempts=len(attempts),
                                  true_independent_trial_count="unknown_missing_history"),
    )
    write_json(EVID / "trial_registry_r7.json", registry_r7)

    total_known = len(reg_variants) + len(attempts)
    return dict(
        registry_audit=registry_audit,
        dsr_sensitivity=dict(
            n_grid=n_grid,
            summary_by_n=n_summary,
            rows=dsr_rows,
            recompute_vs_r6_n25=dict(
                compared=len(diffs_n25),
                max_abs_diff=round(max(diffs_n25), 8) if diffs_n25 else None,
                matches_within_rounding=bool(diffs_n25 and max(diffs_n25) <= 5e-5),
            ),
            method="Bailey & Lopez de Prado (2014) DSR formula; per-row moments from R6 multiple_testing_summary.csv; variance_daily_sharpe_across_trials held fixed at R6 value",
            caveat=("N 仅扫描假设值；真实有效独立试验次数因历史登记不全而未知；固定 var_sr 为简化敏感性，"
                    "不构成乐观显著性结论"),
        ),
        pbo=dict(
            status="INSUFFICIENT_EVIDENCE",
            computed=False,
            reason=("缺少25个预登记变体的逐日收益矩阵（R6输出仅保留聚合行），"
                    "且真实试验总数/历史试验记录不完整；无法按CSCV/PBO框架计算，"
                    "按任务书标注证据不足而非使用低估N"),
        ),
        trial_registry=dict(
            r6_variant_count=len(reg_variants),
            r6_attempt_count=len(attempts),
            r7_trials=len(r7_trials),
            true_independent_trial_count="unknown",
            registry_path="evidence/v2.5.0-R7/trial_registry_r7.json",
        ),
    )


# ----------------------------- T11 -----------------------------
def _block_bootstrap_ci(series, block_len, resamples, seed):
    rng = np.random.default_rng(seed)
    x = np.asarray(series, dtype=float)
    n = len(x)
    n_blocks = int(math.ceil(n / block_len))
    max_start = n - block_len
    means = np.empty(resamples, dtype=float)
    for b in range(resamples):
        starts = rng.integers(0, max_start + 1, size=n_blocks)
        sample = np.concatenate([x[s:s + block_len] for s in starts])[:n]
        means[b] = sample.mean()
    return np.percentile(means, [2.5, 97.5]), float(means.std(ddof=1)), float(means.mean())


def _stationary_bootstrap_ci(series, mean_block_len, resamples, seed):
    rng = np.random.default_rng(seed)
    x = np.asarray(series, dtype=float)
    n = len(x)
    p = 1.0 / max(1.0, float(mean_block_len))
    means = np.empty(resamples, dtype=float)
    for b in range(resamples):
        idx = np.empty(n, dtype=int)
        idx[0] = rng.integers(0, n)
        for t in range(1, n):
            if rng.random() < p:
                idx[t] = rng.integers(0, n)
            else:
                idx[t] = (idx[t - 1] + 1) % n
        means[b] = x[idx].mean()
    return np.percentile(means, [2.5, 97.5]), float(means.std(ddof=1)), float(means.mean())


def bootstrap_analysis():
    real = load_csv(RUN / "bootstrap_block_length_sensitivity.csv")
    real_summary = []
    for r in real:
        real_summary.append(dict(
            variant_key=r.get("variant_key"), window=r.get("window"),
            cost_scenario=r.get("cost_scenario"), regime=r.get("regime"),
            block_length=int(r.get("block_length")),
            block_length_rule=r.get("block_length_rule"),
            ppw_stationary=num(r.get("ppw_stationary")), holding_days=num(r.get("holding_days")),
            method=r.get("method"), resamples=int(r.get("resamples")), seed=int(r.get("seed")),
            mean_daily_ci_width=(round(num(r.get("mean_daily_pct_ci_high")) - num(r.get("mean_daily_pct_ci_low")), 6)
                                 if num(r.get("mean_daily_pct_ci_high")) is not None else None),
            cagr_ci_width=(round(num(r.get("cagr_pct_ci_high")) - num(r.get("cagr_pct_ci_low")), 4)
                           if num(r.get("cagr_pct_ci_high")) is not None else None),
            sharpe_ci_width=(round(num(r.get("sharpe_ci_high")) - num(r.get("sharpe_ci_low")), 4)
                             if num(r.get("sharpe_ci_high")) is not None else None),
            mean_daily_ci=[num(r.get("mean_daily_pct_ci_low")), num(r.get("mean_daily_pct_ci_high"))],
            cagr_ci=[num(r.get("cagr_pct_ci_low")), num(r.get("cagr_pct_ci_high"))],
            sharpe_ci=[num(r.get("sharpe_ci_low")), num(r.get("sharpe_ci_high"))],
        ))
    write_csv(EVID / "g4_bootstrap_real_sensitivity.csv", real_summary)
    by_var = {}
    for r in real_summary:
        by_var.setdefault((r["variant_key"], r["regime"]), []).append(r)
    real_sensitivity = []
    for (v, regime), rows in sorted(by_var.items()):
        widths = [r["cagr_ci_width"] for r in rows if r["cagr_ci_width"] is not None]
        real_sensitivity.append(dict(
            variant_key=v, regime=regime,
            block_lengths=[r["block_length"] for r in rows],
            cagr_ci_width_min=min(widths) if widths else None,
            cagr_ci_width_max=max(widths) if widths else None,
            seed_values=sorted({r["seed"] for r in rows}),
            methods=sorted({r["method"] for r in rows}),
        ))

    # independent synthetic method check (clearly labelled synthetic)
    n = 600
    rng = np.random.default_rng(20261229)
    eps = rng.normal(0.0005, 0.012, size=n)
    ar = np.zeros(n)
    for i in range(1, n):
        ar[i] = 0.35 * ar[i - 1] + eps[i]
    iid_means = ar[rng.integers(0, n, size=(1000, n))].mean(axis=1)
    iid_ci = np.percentile(iid_means, [2.5, 97.5]).tolist()
    synth = dict(
        label="合成",
        series="AR(1) phi=0.35, n=600, seed=20261229",
        true_mean=float(ar.mean()), true_std=float(ar.std(ddof=1)),
        resamples=1000, seed=20261229,
        iid_bootstrap_mean_ci=iid_ci,
        circular_block_L5=_block_bootstrap_ci(ar, 5, 1000, 20261229),
        circular_block_L20=_block_bootstrap_ci(ar, 20, 1000, 20261229),
        stationary_L5=_stationary_bootstrap_ci(ar, 5, 1000, 20261229),
        stationary_L20=_stationary_bootstrap_ci(ar, 20, 1000, 20261229),
    )
    for k in ("circular_block_L5", "circular_block_L20", "stationary_L5", "stationary_L20"):
        ci, sd, mn = synth[k]
        synth[k] = dict(ci95=[float(ci[0]), float(ci[1])], width=float(ci[1] - ci[0]),
                        sd=sd, mean=mn)
    iid_width = float(iid_ci[1] - iid_ci[0])
    synth["iid_width"] = iid_width
    synth["non_iid_width_ratio_vs_iid"] = {
        k: round(synth[k]["width"] / iid_width, 4)
        for k in ("circular_block_L5", "circular_block_L20", "stationary_L5", "stationary_L20")
    }
    synth["block_length_effect"] = dict(
        circular_L20_vs_L5=round(synth["circular_block_L20"]["width"] / synth["circular_block_L5"]["width"], 4),
        stationary_L20_vs_L5=round(synth["stationary_L20"]["width"] / synth["stationary_L5"]["width"], 4),
    )
    return dict(
        real_r6_output=dict(
            source="runs/real_20261228_patched/bootstrap_block_length_sensitivity.csv",
            rows=len(real_summary),
            methods=sorted({r["method"] for r in real_summary}),
            seeds=sorted({r["seed"] for r in real_summary}),
            resamples=sorted({r["resamples"] for r in real_summary}),
            block_lengths=sorted({r["block_length"] for r in real_summary}),
            sensitivity=real_sensitivity,
            note="R6 实测输出显示 L=5 与默认 L=20/PW 下 CAGR/Sharpe/累计 CI 存在块长敏感性",
        ),
        independent_synthetic_check=synth,
        independent_real_rerun=dict(
            status="PAUSED_RESOURCE_GATE",
            note="真实日NAV重抽样需小型真实库回测 trace；当前内存门禁未通过，未执行R7自有真实重抽样",
        ),
        all_ok=bool(real_summary and synth["stationary_L5"]["width"] > 0),
    )


def main():
    out = dict(generated_at=now(), research_version="v2.5.0-R7", status="Research Only / HOLD")
    out["T08_walk_forward"] = audit_walk_forward()
    out["T09_cost_slippage_deferral"] = audit_cost_sensitivity()
    out["T10_dsr_pbo_trial_registry"] = audit_trial_registry_and_dsr()
    out["T11_non_iid_bootstrap"] = bootstrap_analysis()

    # update R7 trial registry result hashes for this script's outputs
    reg_path = EVID / "trial_registry_r7.json"
    if reg_path.exists():
        reg = read_json(reg_path)
        for t in reg.get("r7_trials", []):
            if t["trial_id"] == "R7-G4-METHOD":
                t["result_hash"] = None  # will be sealed in G5 manifest
        write_json(reg_path, reg)

    # gate status
    t08_ok = out["T08_walk_forward"]["all_ok"]
    gaps = []
    if not t08_ok:
        gaps.append("walk_forward_boundary_or_consistency_issue")
    gaps.append("timing_mode_sensitivity_not_implemented")
    gaps.append("pbo_insufficient_daily_panel_and_trial_history")
    gaps.append("independent_real_bootstrap_rerun_paused_resource_gate")
    out["evidence_gaps"] = gaps
    if not t08_ok:
        gate_status = "FAIL_CLOSED"
    else:
        gate_status = "INSUFFICIENT_EVIDENCE_HOLD"
    out["gate"] = dict(
        gate_id="G4",
        status=gate_status,
        fail_closed_triggered=not t08_ok,
        checks=dict(
            walk_forward_boundaries=t08_ok,
            cost_sensitivity_table=bool(out["T09_cost_slippage_deferral"]["all_ok"]),
            trial_registry_append_only_new_file=True,
            dsr_sensitivity_computed=True,
            pbo_computed=False,
            non_iid_bootstrap_method_check=True,
            non_iid_real_rerun=False,
        ),
        note="走步隔离/成本档位/DSR敏感性/非IID自助法方法说明与R6真实输出核验完成；时间模式敏感性、PBO逐日面板与R7真实重抽样未验，维持HOLD",
    )
    write_json(EVID / "g4_methodology.json", out)

    print("G4 written:", EVID / "g4_methodology.json")
    print("G4 status:", gate_status)
    print("T08 folds:", out["T08_walk_forward"]["fold_count"],
          "issues:", len(out["T08_walk_forward"]["boundary_issues"]),
          len(out["T08_walk_forward"]["summary_consistency_issues"]))
    print("T09 cost rows:", out["T09_cost_slippage_deferral"]["cost_scenarios"]["rows"],
          "limit pairs:", out["T09_cost_slippage_deferral"]["limit_policy"]["pair_count"])
    print("T10 dsr summary:", out["T10_dsr_pbo_trial_registry"]["dsr_sensitivity"]["summary_by_n"][:3])
    print("T11 real rows:", out["T11_non_iid_bootstrap"]["real_r6_output"]["rows"],
          "synth widths:", out["T11_non_iid_bootstrap"]["independent_synthetic_check"]["non_iid_width_ratio_vs_iid"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
