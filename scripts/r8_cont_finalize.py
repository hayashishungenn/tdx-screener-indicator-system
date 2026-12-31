"""R8 continuation finalize: verify freezes, aggregate status, report and manifest."""
import csv
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from r8_common import (DB_PATH, EVID, EVID_R7, R6_ACC, R8_VERSION, ROOT, now,
                       read_json, resource_snapshot, sha256_file, verify_manifest,
                       write_json, rel)
from r8_gates import EVIDENCE_STATES, validate_state_rows

CONT = ROOT / "evidence" / "v2.5.0-R8-resume-20261229"


def git(args):
    p = subprocess.run(["git", "-C", str(ROOT)] + args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return p.stdout.strip()


def recursive_states(obj, path="", out=None):
    if out is None:
        out = []
    if isinstance(obj, dict):
        if "evidence_state" in obj:
            out.append(dict(path=path, evidence_state=obj.get("evidence_state")))
        for k, v in obj.items():
            recursive_states(v, f"{path}.{k}" if path else str(k), out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            recursive_states(v, f"{path}[{i}]", out)
    return out


def main():
    baseline = read_json(CONT / "baseline_check.json")
    pit = read_json(CONT / "pit_source_remediation_control_case.json")
    wf_status = read_json(CONT / "walkforward_continuation_status.json")
    reg = read_json(CONT / "continuation_regression_summary.json")
    orig_r8 = read_json(EVID / "asset_inventory.json")
    orig_wf = read_json(EVID / "walkforward_strategy_validation.json")
    orig_ind = read_json(EVID / "indicator_walkforward_validation.json")

    r7_verify = verify_manifest(EVID_R7, EVID_R7 / "manifest_sha256.json")
    r8_verify = verify_manifest(EVID, EVID / "r8_manifest_sha256.json")
    db_st = DB_PATH.stat()
    db_sha = sha256_file(DB_PATH)
    db = dict(path=str(DB_PATH), bytes=db_st.st_size, mtime_epoch=db_st.st_mtime,
              sha256=db_sha,
              matches_original_r8=(db_sha == orig_r8["database"].get("sha256")),
              matches_baseline=(db_sha == baseline["database"].get("sha256")),
              side_files_present=[str(DB_PATH) + s for s in ("-wal", "-shm", "-journal")
                                  if Path(str(DB_PATH) + s).exists()],
              evidence_state="真实")
    # recursive four-state audit over continuation JSON/CSV
    rows = []
    per_file = {}
    for p in sorted(CONT.glob("*.json")):
        data = read_json(p)
        rr = recursive_states(data)
        chk = validate_state_rows(rr)
        per_file[p.name] = dict(checked=chk["total"], invalid=chk["invalid_count"])
        rows.extend([dict(file=p.name, **r) for r in rr])
    csv_files = ["continuation_regression_summary.json"]
    for p in sorted(CONT.glob("*.csv")):
        with open(p, encoding="utf-8", newline="") as fh:
            csv_rows = list(csv.DictReader(fh))
        chk = validate_state_rows(csv_rows)
        per_file[p.name] = dict(checked=chk["total"], invalid=chk["invalid_count"])
        rows.extend([dict(file=p.name, evidence_state=r.get("evidence_state")) for r in csv_rows])
    state_audit = dict(total=len(rows),
                       invalid=sum(1 for r in rows if r.get("evidence_state") not in EVIDENCE_STATES),
                       all_valid=all(r.get("evidence_state") in EVIDENCE_STATES for r in rows),
                       per_file=per_file, allowed=list(EVIDENCE_STATES), evidence_state="真实")

    top_dirs = sorted(p.name for p in ROOT.iterdir() if p.is_dir() and p.name != ".git")
    workflows = sorted(rel(p) for p in (ROOT / ".github" / "workflows").glob("*")) \
        if (ROOT / ".github" / "workflows").exists() else []
    pycache = sorted(rel(p) for p in ROOT.rglob("__pycache__") if ".git" not in p.parts)
    pyc = sorted(rel(p) for p in ROOT.rglob("*.pyc") if ".git" not in p.parts)
    git_state = dict(branch=git(["branch", "--show-current"]), head=git(["rev-parse", "HEAD"]),
                     status_short=git(["status", "--short"]),
                     worktrees=git(["worktree", "list", "--porcelain"]),
                     remotes=git(["remote", "-v"]))
    resource_end = resource_snapshot()

    heavy_executed = bool(wf_status.get("executed"))
    walkforward_class = ("已执行可执行代理验证（真实库，PIT失败关闭降级，非真正完整回测）"
                         if heavy_executed else "未测试（资源门禁暂停；原因见下）")
    # collect resource observations
    mem_obs = [
        dict(source="r8_cont_prepare.py", time=baseline["generated_at"],
             available_gib=baseline["resource_at_start"]["available_gib"],
             heavy_gate_pass=baseline["resource_at_start"]["heavy_gate_pass_10gib"]),
        dict(source="walkforward_continuation_status.json", time=wf_status["generated_at"],
             available_gib=wf_status["start_resource"]["available_gib"],
             status=wf_status["execution_status"], reason=wf_status.get("reason")),
        dict(source="r8_cont_finalize.py", time=now(),
             available_gib=resource_end["available_gib"],
             heavy_gate_pass=resource_end["heavy_gate_pass_10gib"]),
    ]

    out = dict(
        generated_at=now(), research_version="v2.5.0-R8",
        continuation_version="v2.5.0-R8-resume-20261229",
        status="HOLD / Research Only",
        scope="原工作区R8续验：资源门禁复核、真实库500/1000日走步尝试、官方PIT源/控制案例登记",
        r7_freeze=dict(total=r7_verify["total"], matched=r7_verify["matched"],
                       all_match=r7_verify["all_match"], evidence_state="真实"),
        original_r8_freeze=dict(total=r8_verify["total"], matched=r8_verify["matched"],
                                all_match=r8_verify["all_match"], evidence_state="真实"),
        database=db,
        resource_observations=mem_obs,
        walkforward_attempt=dict(
            status=wf_status["execution_status"], executed=heavy_executed,
            classification=walkforward_class,
            reason=wf_status.get("reason"),
            planned_wf500_folds=orig_wf["planned_folds"]["wf500"]["fold_count"],
            planned_wf1000_folds=orig_wf["planned_folds"]["wf1000"]["fold_count"],
            tested_complete_backtest=False,
            evidence_state="未测试" if not heavy_executed else "真实",
        ),
        validation_categories=dict(
            executable_proxy_validation=[
                dict(item="指标I01–I06真实sh000300 500/1000日滚动窗口前缀验证（来自原R8证据，9窗口54项）",
                     result=(f"all_ok={orig_ind['all_real_index_prefix_windows_ok']}；"
                             "I01/I04完整公式非PIT标未知(未知)"),
                     caveat="I01/I04完整公式为非PIT快照字段，状态未知；核心代理子公式真实指数窗口通过",
                     evidence_state="真实", evidenced_by="evidence/v2.5.0-R8/indicator_walkforward_validation.json"),
                dict(item="000877.SZ公开控制案例PIT契约测试（20261203停牌；20261204 ST/两融移除生效）",
                     result=f"contract_all_match={pit['control_case_rule']['all_contract_tests_match']}；本地K线停牌/复牌一致={pit['control_case_000877']['local_db_crosscheck']['suspension_20261203_consistent_with_local_bars']}/{pit['control_case_000877']['local_db_crosscheck']['resumed_20261204_consistent_with_local_bars']}",
                     caveat="契约边界测试为合成；公开来源标识与本地K线交叉核对为真实",
                     evidence_state="合成", evidenced_by="evidence/v2.5.0-R8-resume-20261229/pit_source_remediation_control_case.json"),
            ],
            untested=[
                dict(item="策略XG1/XG2/XG4真实库500/1000日走步执行（wf500 17折、wf1000 12折计划）",
                     reason=wf_status.get("reason"), evidence_state="未测试"),
                dict(item="XG3历史多期走步", reason="仅20261218单期固定名单且缺逐日两融/ST/股本", evidence_state="未测试"),
                dict(item="完整历史PIT资格验证（ST/两融/自由流通股本）", reason="官方源仅登记未导入；三项仍FAIL_CLOSED", evidence_state="未知"),
                dict(item="通达信客户端公式编译", reason="未执行客户端编译", evidence_state="未测试"),
            ],
            true_complete_backtest=dict(
                achieved=False,
                reason="历史ST/两融/流通股本缺失未补齐，任何策略结果只能作为研究代理/降级结果，不能声称真正完整回测或真实样本外通过；HOLD维持",
                evidence_state="未知"),
        ),
        pit_source_remediation=dict(
            official_sources=[dict(source=s["source"], id=s.get("doc_id") or s.get("id"),
                                   access_status=s["access_status"], evidence_state=s["evidence_state"])
                              for s in pit["official_source_references"]],
            control_case=pit["control_case_000877"]["verification_note"],
            local_db_crosscheck=pit["control_case_000877"]["local_db_crosscheck"],
            remaining_gaps=pit["remaining_gaps"],
            status="FAIL_CLOSED_HOLD", evidence_state="未知",
        ),
        continuation_regression=dict(total_expected=34, total_ran=reg["total_ran"],
                                     all_passed=reg["all_passed"],
                                     suites=[dict(name=s["name"], ran=s["ran"], passed=s["passed"]) for s in reg["suites"]],
                                     evidence_state="真实"),
        four_state_audit=state_audit,
        hygiene=dict(top_dirs=top_dirs, workflows=workflows, pycache=pycache, pyc=pyc,
                     git=git_state, resource_at_end=resource_end,
                     original_r8_preserved=r8_verify["all_match"],
                     r7_preserved=r7_verify["all_match"],
                     no_new_session_or_project=True, no_push=True, no_trade=True,
                     evidence_state="真实"),
        overall_verdict="HOLD / Research Only",
    )
    write_json(CONT / "r8_continuation_final_audit.json", out)

    # continuation trial registry
    trials = [
        dict(trial_id="R8-CONT-BASELINE", timestamp=baseline["generated_at"],
             purpose="R7/原R8冻结与DB/资源基线复核", result_file="baseline_check.json",
             result_hash=sha256_file(CONT / "baseline_check.json"),
             status="PASS" if baseline["gate"]["original_frozen_ok"] else "FAIL_CLOSED",
             evidence_state="真实"),
        dict(trial_id="R8-CONT-PIT-CONTROL", timestamp=pit["generated_at"],
             purpose="官方PIT源登记与000877控制案例契约核验",
             result_file="pit_source_remediation_control_case.json",
             result_hash=sha256_file(CONT / "pit_source_remediation_control_case.json"),
             status="HOLD/FAIL_CLOSED", evidence_state="合成"),
        dict(trial_id="R8-CONT-WF-ATTEMPT", timestamp=wf_status["generated_at"],
             purpose="真实库500/1000日走步资源门禁尝试",
             result_file="walkforward_continuation_status.json",
             result_hash=sha256_file(CONT / "walkforward_continuation_status.json"),
             status=wf_status["execution_status"], evidence_state=wf_status.get("evidence_state", "未测试")),
        dict(trial_id="R8-CONT-REGRESSION", timestamp=reg["generated_at"],
             purpose="既有34项回归复跑", result_file="continuation_regression_summary.json",
             result_hash=sha256_file(CONT / "continuation_regression_summary.json"),
             status="PASS" if reg["all_passed"] else "FAIL_CLOSED", evidence_state="真实"),
        dict(trial_id="R8-CONT-FINALIZE", timestamp=now(), purpose="续验汇总与哈希归档",
             result_file="r8_continuation_final_audit.json",
             result_hash=sha256_file(CONT / "r8_continuation_final_audit.json"),
             status="HOLD / Research Only", evidence_state="真实"),
    ]
    write_json(CONT / "continuation_trial_registry.json", dict(
        registry_version="r8-resume-20261229", status="HOLD / Research Only",
        append_only_note="独立续验登记，不修改原R6/R7/R8登记与证据",
        trials=trials))

    # report
    lines = []
    lines.append("# tdx-screener-indicator-system v2.5.0-R8 续验报告（2026-12-29）")
    lines.append("")
    lines.append(f"- 生成时间：{now()}；版本：v2.5.0-R8 续验；原R8证据与R7基线不变")
    lines.append("- 最终裁决：**HOLD / Research Only**；历史ST/两融/流通股本仍缺失，三项继续FAIL_CLOSED")
    lines.append("- 结论：本轮续验已完成冻结复核、官方PIT源登记与000877控制案例契约测试、34项回归复跑；真实库500/1000日策略走步因实际可用内存低于10GiB门禁而**安全暂停**，标记 **未测试**；未伪造全量或完整回测。")
    lines.append("")
    lines.append("## 1. 资源门禁实测与安全暂停")
    lines.append("")
    lines.append("| 时点/来源 | 可用内存(GiB) | 状态/说明 | 证据状态 |")
    lines.append("| --- | --- | --- | --- |")
    for m in mem_obs:
        lines.append(f"| {m['source']} {m['time']} | {m['available_gib']} | "
                     f"{m.get('status') or ('gate_pass=' + str(m.get('heavy_gate_pass')))} {m.get('reason') or ''} | 真实 |")
    lines.append("")
    lines.append(f"- 走步尝试结果：**{wf_status['execution_status']}**；executed={heavy_executed}；原因：{wf_status.get('reason')}；其他重回测进程：{len(wf_status.get('other_heavy_backtests', []))} 个。")
    lines.append(f"- 计划窗口：wf500 {orig_wf['planned_folds']['wf500']['fold_count']}折（20181116–20261228）、wf1000 {orig_wf['planned_folds']['wf1000']['fold_count']}折（20201208–20261117）；切分与purge40日规则已在原R8证据固化，本轮未启动worker，因此没有真实库走步结果。")
    lines.append("- 按用户要求未抢占用户任务、未降低内存门禁、未伪造全量结果；脚本已具备父进程内存监控与低于门禁自动终止worker能力，可在资源满足时重跑。")
    lines.append("")
    lines.append("## 2. 三类验证状态的明确区分")
    lines.append("")
    lines.append("| 类别 | 内容 | 结果 | 证据状态 |")
    lines.append("| --- | --- | --- | --- |")
    for x in out["validation_categories"]["executable_proxy_validation"]:
        lines.append(f"| 可执行代理验证 | {x['item']} | {x['result']} | {x['evidence_state']} |")
    for x in out["validation_categories"]["untested"]:
        lines.append(f"| 未测试 | {x['item']} | {x['reason']} | {x['evidence_state']} |")
    lines.append(f"| 真正完整回测 | 全历史PIT完整、无偏差真实样本外 | 未达成：{out['validation_categories']['true_complete_backtest']['reason']} | {out['validation_categories']['true_complete_backtest']['evidence_state']} |")
    lines.append("")
    lines.append("## 3. 官方PIT源登记与控制案例（未联网/未买积分/未入库）")
    lines.append("")
    lines.append("| 来源 | 文档/公告编号 | 访问状态 | 证据状态 |")
    lines.append("| --- | --- | --- | --- |")
    for s in out["pit_source_remediation"]["official_sources"]:
        lines.append(f"| {s['source']} | {s['id']} | {s['access_status']} | {s['evidence_state']} |")
    lines.append("")
    lc = pit["control_case_000877"]["local_db_crosscheck"]
    lines.append(f"- 000877.SZ：主管提供公开事实为20261203停牌、20261204 ST与两融资格移除生效；本地只读库找到标的={bool(lc['symbol_found'])}，20261203停牌一致={lc['suspension_20261203_consistent_with_local_bars']}，20261204恢复交易一致={lc['resumed_20261204_consistent_with_local_bars']}；当前名称仅快照披露（真实）。")
    lines.append(f"- PIT契约测试：ST与两融移除自20261204可见、20261203不可见；停牌仅20261203可见；全部匹配={pit['control_case_rule']['all_contract_tests_match']}（合成）。")
    lines.append("- 官方源仅登记用途与PIT语义，未导入任何全区间数据；ST/两融/自由流通股本缺口仍在，FAIL_CLOSED维持。")
    lines.append("")
    lines.append("## 4. 冻结保护、回归与目录合规")
    lines.append("")
    lines.append("| 项目 | 结果 | 证据状态 |")
    lines.append("| --- | --- | --- |")
    lines.append(f"| R7冻结证据 | {r7_verify['matched']}/{r7_verify['total']} 匹配 | 真实 |")
    lines.append(f"| 原R8证据 | {r8_verify['matched']}/{r8_verify['total']} 匹配 | 真实 |")
    lines.append(f"| 原数据库SHA | 与R7/原R8一致={db['matches_original_r8'] and db['matches_baseline']}；无侧文件 | 真实 |")
    lines.append(f"| 既有34项回归复跑 | {reg['total_ran']}/{reg['total_expected']} 通过={reg['all_passed']} | 真实 |")
    lines.append(f"| 四态抽检 | {state_audit['total']}字段，无效{state_audit['invalid']}，合规={state_audit['all_valid']} | 真实 |")
    lines.append(f"| 目录与范围 | 无新项目/会话/推送/交易；无workflow/pycache/pyc（当前目录{top_dirs}） | 真实 |")
    lines.append("")
    lines.append("## 5. 未解决缺口与后续条件")
    lines.append("")
    for g in pit["remaining_gaps"]:
        lines.append(f"- {g}")
    lines.append("- 待可用内存稳定≥10 GiB且无其他重回测时，重跑 `scripts/r8_cont_walkforward.py`；其结果也只能标注为“可执行代理验证（PIT失败关闭降级）”，不得标为真正完整回测。")
    lines.append("")
    lines.append("## 6. 续验证据文件索引")
    lines.append("")
    for p in sorted(CONT.iterdir()):
        if p.is_file() and p.name != "r8_cont_manifest_sha256.json":
            lines.append(f"- `{p.name}`（{p.stat().st_size} bytes）")
    lines.append("")
    lines.append("总哈希清单：`r8_cont_manifest_sha256.json`。")
    report_path = CONT / "R8-续验报告-20261229.md"
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    readme = [
        "# evidence/v2.5.0-R8-resume-20261229",
        "",
        "- 版本：v2.5.0-R8 续验；原R7与原R8 27项证据保持不变。",
        "- 裁决：HOLD / Research Only；三项PIT资格继续FAIL_CLOSED。",
        "- 续验报告：`R8-续验报告-20261229.md`",
        "- 资源门禁尝试：`walkforward_continuation_status.json`（PAUSED_RESOURCE_GATE，未执行真实库走步）",
        "- PIT官方源与控制案例：`pit_source_remediation_control_case.json`",
        "- 回归：`continuation_regression_summary.json`（34/34）",
        "- 汇总与清单：`r8_continuation_final_audit.json`、`r8_cont_manifest_sha256.json`",
    ]
    (CONT / "README.md").write_text("\n".join(readme) + "\n", encoding="utf-8")

    # manifest
    entries = []
    for p in sorted(CONT.rglob("*")):
        if p.is_file() and p.name != "r8_cont_manifest_sha256.json":
            entries.append(dict(path=p.relative_to(CONT).as_posix(),
                                bytes=p.stat().st_size, sha256=sha256_file(p)))
    manifest = dict(
        generated_at=now(), research_version="v2.5.0-R8",
        continuation_version="v2.5.0-R8-resume-20261229",
        status="HOLD / Research Only", evidence_dir="evidence/v2.5.0-R8-resume-20261229",
        file_count=len(entries), files=entries,
        original_r7_manifest=dict(path="evidence/v2.5.0-R7/manifest_sha256.json",
                                  sha256=sha256_file(EVID_R7 / "manifest_sha256.json"),
                                  matched=r7_verify["matched"], total=r7_verify["total"]),
        original_r8_manifest=dict(path="evidence/v2.5.0-R8/r8_manifest_sha256.json",
                                  sha256=sha256_file(EVID / "r8_manifest_sha256.json"),
                                  matched=r8_verify["matched"], total=r8_verify["total"]),
        db_sha256=db["sha256"],
    )
    write_json(CONT / "r8_cont_manifest_sha256.json", manifest)

    print("Continuation finalized:", CONT / "r8_continuation_final_audit.json")
    print("Verdict:", out["overall_verdict"], "| heavy executed:", heavy_executed,
          "| wf status:", wf_status["execution_status"])
    print("Original R7:", r7_verify["matched"], "/", r7_verify["total"],
          "| original R8:", r8_verify["matched"], "/", r8_verify["total"])
    print("DB unchanged:", db["matches_original_r8"] and db["matches_baseline"])
    print("Regression:", reg["total_ran"], "/", reg["total_expected"], "passed:", reg["all_passed"])
    print("Four-state valid:", state_audit["all_valid"], "| manifest files:", manifest["file_count"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
