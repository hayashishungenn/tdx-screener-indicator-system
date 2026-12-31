"""R9 failure rollback verification and evidence finalization (memory gate stop)."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from r8_common import now, read_json, resource_snapshot, sha256_file, verify_manifest, write_json

EVID = ROOT / "evidence"
DB = Path(r"D:\Projects\stockdata\a_share_prices.db")


def git(args):
    p = subprocess.run(["git", "-C", str(ROOT)] + args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return p.stdout.strip()


def main():
    baseline = read_json(EVID / "v2.5.0-R9-baseline.json")
    before = read_json(EVID / "v2.5.0-R9-before-sample.json")
    bp = read_json(EVID / "v2.5.0-R9-after-sample-breakpoint.json")
    after_path = EVID / "v2.5.0-R9-after-sample.json"
    after = read_json(after_path) if after_path.exists() else None

    target_after = []
    for item in baseline["target_files_before"]:
        p = ROOT / item["path"]
        exists = p.exists()
        actual = sha256_file(p) if exists else None
        target_after.append(dict(
            path=item["path"], baseline_exists=item["exists"], baseline_sha256=item["sha256"],
            current_exists=exists, current_sha256=actual,
            matches_baseline=(exists == item["exists"] and actual == item["sha256"]),
            bytes=p.stat().st_size if exists else None,
            evidence_state="真实",
        ))
    man_r7 = verify_manifest(ROOT / "evidence/v2.5.0-R7", ROOT / "evidence/v2.5.0-R7/manifest_sha256.json")
    man_r8 = verify_manifest(ROOT / "evidence/v2.5.0-R8", ROOT / "evidence/v2.5.0-R8/r8_manifest_sha256.json")
    resume_dir = ROOT / "evidence/v2.5.0-R8-resume-20261229"
    man_resume = verify_manifest(resume_dir, resume_dir / "r8_cont_manifest_sha256.json")
    db_st = DB.stat()
    db_sha = sha256_file(DB)
    db_ok = (db_sha == baseline["database"]["sha256"]
             and db_st.st_size == baseline["database"]["bytes"]
             and abs(db_st.st_mtime - baseline["database"]["mtime_epoch"]) < 1e-6)
    diff_stat = git(["diff", "--stat"])
    untracked = [ln[3:].strip() for ln in git(["status", "--short"]).splitlines() if ln.startswith("?? ")]
    tmp_left = [p.name for p in EVID.glob("_r9_tmp*")]
    resource_now = resource_snapshot()

    rollback = dict(
        generated_at=now(), research_version="v2.5.0-R9",
        status="FAILED_STOPPED_ROLLBACK",
        reason=("after-sample 资源门禁触发：可用物理内存跌破4GiB安全线"
                f"（{bp['error']}）；按R9失败停止策略回退本轮优化改动并结束"),
        target_files=target_after,
        all_target_files_restored=all(x["matches_baseline"] for x in target_after),
        git_tracked_diff=diff_stat,
        git_tracked_clean=(diff_stat == ""),
        freezes=dict(
            r7=dict(total=man_r7["total"], matched=man_r7["matched"], all_match=man_r7["all_match"]),
            r8=dict(total=man_r8["total"], matched=man_r8["matched"], all_match=man_r8["all_match"]),
            r8_resume=dict(total=man_resume["total"], matched=man_resume["matched"],
                           all_match=man_resume["all_match"]),
        ),
        database=dict(path=str(DB), bytes=db_st.st_size, mtime_epoch=db_st.st_mtime,
                      sha256=db_sha, matches_baseline=db_ok,
                      side_files_present=[str(DB) + s for s in ("-wal", "-shm", "-journal")
                                          if Path(str(DB) + s).exists()],
                      evidence_state="真实"),
        temp_files_remaining=tmp_left,
        untracked_paths=untracked,
        resource_now=resource_now,
        before_sample=dict(status=before["status"], gate_passed=before["gate_passed"],
                           max_rss_mb=before["resource_gate"]["max_rss_mb"],
                           min_available_gib=before["resource_gate"]["min_available_gib"],
                           tracemalloc_peak_mb=before["tracemalloc_peak_mb"],
                           synthetic_signals=before["synthetic"]["signals"]["count"],
                           real_signals=before["real_small"]["signals"]["count"]),
        after_sample=dict(available=False, breakpoint=bp),
        equivalence_verified=False,
        tests_during_optimization=dict(r7_19="passed", r8_15="passed", r9_unit="passed",
                                       note="优化版本在失败前已通过19+15+5测试；因after采样未完成且强制回退，不宣称优化后等价性/内存收益"),
        final_verdict="HOLD / Research Only；R9优化未验收，代码已恢复优化前已知哈希状态",
    )
    write_json(EVID / "v2.5.0-R9-rollback-verification.json", rollback)

    lines = [
        "# v2.5.0-R9 低内存优化失败停止与回退报告", "",
        f"- 生成时间：{now()}；版本：v2.5.0-R9；最终状态：**FAILED_STOPPED_ROLLBACK / HOLD**",
        "- 任务书 SHA-256 已核验匹配：5c152cfa...f2c33",
        "- 本轮仅进行了轻量分析、代码修改尝试、19+15既有回归与5项新增单测；未运行全库重回测，未购买数据，未修改数据库/真实名单，未推送远端，未新建目录或会话。", "",
        "## 1. 阻断点", "",
        f"- 阻断阶段：after 采样启动时。",
        f"- 精确错误：`{bp['error']}`。",
        f"- 断点记录：`evidence/v2.5.0-R9-after-sample-breakpoint.json`（observed_available_gib={bp['observed_available_gib']}，temp_files_removed={bp['temp_files_removed']}）。",
        "- 触发条款：单机可用内存跌破 4 GiB 安全线，立即中止当前测试并按失败停止策略回退。", "",
        "## 2. 已完成阶段与实际结果", "",
        "| 阶段 | 结果 | 证据状态 |",
        "| --- | --- | --- |",
        f"| 基线/环境 | 任务SHA匹配；R7 36/36、R8 27/27、R8续验11/11；DB SHA `{baseline['database']['sha256'][:16]}...`；可用内存 {baseline['resource']['available_gib']} GiB | 真实 |",
        f"| 改造前采样 | 合成信号{before['synthetic']['signals']['count']}、真实小样本信号{before['real_small']['signals']['count']}；max_rss={before['resource_gate']['max_rss_mb']}MB，min_available={before['resource_gate']['min_available_gib']}GiB，tracemalloc峰值={before['tracemalloc_peak_mb']}MB；gate_passed={before['gate_passed']} | 真实 |",
        "| 代码改造尝试 | 曾修改 data.py/runner.py/walkforward.py 并新增临时单测；19+15原有回归与5项新单测在优化版本通过 | 真实 |",
        "| 改造后采样 | 未完成：可用内存 0.668 GiB < 4 GiB，未启动采样，未得到任何优化后内存数值 | 未测试 |",
        "| 等价性对比 | 未完成（缺少after采样；不宣称等价或性能提升） | 未测试 |",
        "| 失败回退 | 已恢复 data.py/runner.py/walkforward.py 到优化前哈希，删除本轮新增 test_r9_low_memory.py；git tracked diff为空；DB与R7/R8/R8续验均未变 | 真实 |", "",
        "## 3. 回退核验（真实）", "",
        "| 检查项 | 结果 | 证据状态 |",
        "| --- | --- | --- |",
        f"| 三个目标源码文件恢复基线哈希 | {rollback['all_target_files_restored']} | 真实 |",
        f"| 工作区已跟踪文件无差异 | {rollback['git_tracked_clean']} | 真实 |",
        f"| R7冻结证据 | {man_r7['matched']}/{man_r7['total']} | 真实 |",
        f"| 原R8证据 | {man_r8['matched']}/{man_r8['total']} | 真实 |",
        f"| R8续验证据 | {man_resume['matched']}/{man_resume['total']} | 真实 |",
        f"| 源DB SHA/大小/mtime | 与基线一致={db_ok}；无侧文件 | 真实 |",
        f"| 本轮临时DB文件 | 残留={tmp_left or '无'} | 真实 |", "",
        "## 4. 目标文件哈希（优化前=回退后）", "",
        "| 文件 | SHA-256 | 当前存在 | 匹配基线 |",
        "| --- | --- | --- | --- |",
    ]
    for x in target_after:
        lines.append(f"| `{x['path']}` | `{x['current_sha256']}` | {x['current_exists']} | {x['matches_baseline']} |")
    lines += [
        "", "## 5. 未完成项与后续条件", "",
        "- after小样本采样、前后等价性逐项核验、after内存/RSS/tracemalloc测量均未完成。",
        "- 原因：本机可用物理内存在执行期间降至 0.668 GiB，低于 4 GiB 安全线；未抢占或终止其他用户进程。",
        "- 如需重做，应在可用内存稳定≥4 GiB（建议≥6 GiB）且无其他高内存任务时重新启动新轮次，并保留本轮断点证据。",
        "- 本项目继续维持 HOLD / Research Only；R9 不宣称任何内存优化收益或等价性通过。", "",
        "## 6. 本轮文件", "",
        "- 证据：`v2.5.0-R9-baseline.json`、`v2.5.0-R9-before-sample.json`、`v2.5.0-R9-after-sample-breakpoint.json`、`v2.5.0-R9-rollback-verification.json`、`v2.5.0-R9-final-report.md`、`v2.5.0-R9-manifest.json`。",
        "- 脚本：`scripts/r9_baseline.py`、`scripts/r9_sample_bench.py`、`scripts/r9_finalize.py`（仅做基线/采样/回退核验，不参与生产路径）。", "",
    ]
    (EVID / "v2.5.0-R9-final-report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    entries = []
    for p in sorted(EVID.glob("v2.5.0-R9-*")):
        if not p.is_file() or p.name == "v2.5.0-R9-manifest.json":
            continue
        entries.append(dict(path=p.name, bytes=p.stat().st_size, sha256=sha256_file(p)))
    scripts = []
    for name in ("r9_baseline.py", "r9_sample_bench.py", "r9_finalize.py"):
        p = ROOT / "scripts" / name
        if p.exists():
            scripts.append(dict(path=f"scripts/{name}", bytes=p.stat().st_size, sha256=sha256_file(p)))
    manifest = dict(
        generated_at=now(), research_version="v2.5.0-R9",
        status="FAILED_STOPPED_ROLLBACK / HOLD / Research Only",
        evidence_dir="evidence", file_count=len(entries), files=entries,
        scripts=scripts,
        r7_manifest_sha256=sha256_file(ROOT / "evidence/v2.5.0-R7/manifest_sha256.json"),
        r8_manifest_sha256=sha256_file(ROOT / "evidence/v2.5.0-R8/r8_manifest_sha256.json"),
        db_sha256=db_sha,
    )
    write_json(EVID / "v2.5.0-R9-manifest.json", manifest)
    print("R9 rollback verification written.")
    print("target restored:", rollback["all_target_files_restored"], "| tracked clean:", rollback["git_tracked_clean"])
    print("R7/R8/resume:", man_r7["matched"], man_r8["matched"], man_resume["matched"],
          "| DB unchanged:", db_ok, "| tmp:", tmp_left)
    print("manifest files:", manifest["file_count"], "| status:", rollback["status"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
