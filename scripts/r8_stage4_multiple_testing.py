"""R8 Stage 4: PBO / DSR prerequisite judgment ('judge first, then compute')."""
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from r8_common import (EVID, EVID_R7, R6_ACC, R8_VERSION, now, read_json,
                       sha256_file, write_json)
from r8_gates import EVIDENCE_STATES, validate_state_rows


def main():
    run_pat = R6_ACC / "runs" / "real_20261228_patched"
    reg6 = read_json(run_pat / "experiment_registry.json")
    reg7 = read_json(EVID_R7 / "trial_registry_r7.json")
    r7_g4 = read_json(EVID_R7 / "g4_methodology.json")
    with open(run_pat / "multiple_testing_summary.csv", encoding="utf-8", newline="") as fh:
        mt_rows = list(csv.DictReader(fh))
    stat_variants = [r for r in mt_rows if r.get("sharpe_daily") not in (None, "")]
    sample_lengths = sorted({int(r["n_return_obs"]) for r in mt_rows
                             if r.get("n_return_obs") not in (None, "")})

    variant_count = int(reg6.get("variant_count", len(reg6.get("variants", []))))
    attempts = reg6.get("attempts", [])
    r7_trials = reg7.get("r7_trials", [])
    r8_trials = [
        dict(trial_id="R8-STAGE0-INVENTORY", timestamp=now(),
             purpose="目录盘点、R7冻结与只读基线", type="methodology_gate",
             result_file="asset_inventory.json",
             result_hash=sha256_file(EVID / "asset_inventory.json") if (EVID / "asset_inventory.json").exists() else None),
        dict(trial_id="R8-STAGE1-PIT", timestamp=now(),
             purpose="点时资格与失败关闭门禁", type="methodology_gate",
             result_file="pit_qualification_audit.json",
             result_hash=sha256_file(EVID / "pit_qualification_audit.json") if (EVID / "pit_qualification_audit.json").exists() else None),
        dict(trial_id="R8-STAGE2-WF-STRATEGY", timestamp=now(),
             purpose="500/1000日策略走步切分与资源门禁", type="validation_design",
             result_file="walkforward_strategy_validation.json",
             result_hash=sha256_file(EVID / "walkforward_strategy_validation.json") if (EVID / "walkforward_strategy_validation.json").exists() else None),
        dict(trial_id="R8-STAGE2-WF-INDICATOR", timestamp=now(),
             purpose="500/1000日指标滚动前缀验证", type="validation_check",
             result_file="indicator_walkforward_validation.json",
             result_hash=sha256_file(EVID / "indicator_walkforward_validation.json") if (EVID / "indicator_walkforward_validation.json").exists() else None),
        dict(trial_id="R8-STAGE3-BOUNDARIES", timestamp=now(),
             purpose="偏差与样本边界核验", type="validation_check",
             result_file="bias_boundary_audit.json",
             result_hash=sha256_file(EVID / "bias_boundary_audit.json") if (EVID / "bias_boundary_audit.json").exists() else None),
    ]
    # none of R8 stages adds a strategy variant or parameter search; all are audit gates.
    known_strategy_variants = variant_count
    known_r7_r8_gate_trials = len(r7_trials) + len(r8_trials)
    true_independent_strategy_trials = "unknown"
    gaps = [
        "R1–R6历史策略变体的真实独立试验总数与逐试验时间戳/结果哈希不完整，无法确认有效独立试验次数N",
        "PBO/CSCV需要多配置(25个预登记变体)的逐日收益/NAV面板与分组矩阵；R6/R7输出仅保留聚合统计行，未保留逐日面板",
        "R8未执行参数网格搜索(禁止)；新审计门禁不构成策略变体，不能计入策略试验数",
    ]
    pbo = dict(
        method="Bailey et al. Probability of Backtest Overfitting (CSCV/PBO)",
        prerequisite_check=dict(
            requires_complete_trial_history=True, complete_trial_history=False,
            requires_per_trial_return_matrix=True, per_trial_return_matrix_available=False,
            requires_group_matrix_dimensions=True, group_matrix_dimensions=None,
            sample_length_obs=sample_lengths, known_pre_registered_variants=known_strategy_variants,
            true_independent_trial_count=true_independent_strategy_trials,
        ),
        decision="未计算（样本/试验数不足且缺少逐日配置矩阵）",
        computed=False, output_value=None, evidence_state="未测试",
        gaps=gaps,
    )
    dsr = dict(
        method="Bailey & Lopez de Prado (2014) Deflated Sharpe Ratio",
        prerequisite_check=dict(
            requires_trial_count_N=True, trial_count_N=true_independent_strategy_trials,
            known_pre_registered_N=known_strategy_variants,
            sample_length_obs=sample_lengths,
            moments_rows_available=len(stat_variants),
            independent_trial_assumption_verified=False,
        ),
        decision="未计算（真实有效独立试验次数N未知；R7按假设N的敏感性表仅作历史条件性证据，不构成R8正式推断）",
        computed=False, output_value=None, evidence_state="未测试",
        prior_r7_conditional_sensitivity=dict(
            source="evidence/v2.5.0-R7/g4_dsr_sensitivity.csv",
            note="R7在假设N=25..1000并固定var_sr下给出的条件敏感性，不视为满足R8前提的正式DSR结论",
            evidence_state="真实",
        ),
        gaps=gaps[:2],
    )
    rows_for_state = [pbo, dsr] + r8_trials
    for x in r8_trials:
        x["evidence_state"] = "真实"
    state_check = validate_state_rows(rows_for_state)
    out = dict(
        generated_at=now(), research_version=R8_VERSION, status="HOLD / Research Only",
        principle="先判定、后计算；前提不满足即明示未计算，不强行输出PBO/DSR数值",
        trial_inventory=dict(
            r6_pre_registered_variants=variant_count,
            r6_attempts=len(attempts),
            r7_gate_trials=len(r7_trials),
            r8_gate_trials=len(r8_trials),
            known_gate_trials_total=known_r7_r8_gate_trials,
            true_independent_strategy_trials=true_independent_strategy_trials,
            sample_lengths_obs=sample_lengths,
            evaluable_variant_rows=len(stat_variants),
            mt_rows=len(mt_rows),
            parameter_grid_search=dict(
                status="not_performed_prohibited",
                source="R6 experiment_registry attempt PARAM-GRID-SEARCH"),
        ),
        pbo=pbo,
        dsr=dsr,
        gate_G08=dict(
            status="PASS_DECLINED_INSUFFICIENT",
            forced_numeric_output=False,
            note="未在前提不足时强行输出PBO/DSR数值；明确披露缺口"),
        four_state_audit=state_check,
        r8_trial_registry="evidence/v2.5.0-R8/trial_registry_r8.json",
    )
    write_json(EVID / "multiple_testing_applicability.json", out)
    write_json(EVID / "trial_registry_r8.json", dict(
        registry_version="r8-2026-12-29", status="HOLD / Research Only",
        append_only_note="新建R8登记表，不修改R6/R7登记表；记录R8审计门禁事件，不计入策略试验数",
        r6_r7_snapshot=dict(r6_variants=variant_count, r6_attempts=len(attempts),
                            r7_trials=len(r7_trials)),
        r8_trials=r8_trials,
        true_independent_strategy_trials="unknown_missing_history",
    ))

    lines = ["# v2.5.0-R8 多重检验适用性判定（PBO / DSR）", "",
             f"- 生成时间：{now()}；版本：{R8_VERSION}；状态：HOLD / Research Only",
             "- 原则：先判定、后计算；前提不满足即明示未计算。", "",
             "## 试验与样本清点（真实）", "",
             f"- R6预登记策略变体：{variant_count}；R6历史尝试记录：{len(attempts)}；R7审计门禁：{len(r7_trials)}；R8审计门禁：{len(r8_trials)}",
             f"- 样本长度（收益观测数）：{sample_lengths}；可评估变体聚合行：{len(stat_variants)}/{len(mt_rows)}",
             f"- 真实有效独立策略试验数N：**未知**（历史登记不全）；参数网格搜索：未执行/禁止",
             "", "## 判定结果", "",
             f"- PBO：**{pbo['decision']}**；证据状态：{pbo['evidence_state']}",
             f"- DSR：**{dsr['decision']}**；证据状态：{dsr['evidence_state']}",
             f"- G-08：**{out['gate_G08']['status']}**（未强行输出数值）",
             "", "## 缺口", ""]
    for g in gaps:
        lines.append(f"- {g}")
    lines += ["", f"- 四态抽检：{state_check['total']}行，无效{state_check['invalid_count']}，合规={state_check['all_valid']}", ""]
    (EVID / "multiple_testing_applicability.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("R8 Stage4 written:", EVID / "multiple_testing_applicability.json")
    print("PBO:", pbo["decision"], "| DSR:", dsr["decision"], "| states valid:", state_check["all_valid"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
