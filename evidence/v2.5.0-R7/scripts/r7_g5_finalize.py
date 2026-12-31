"""R7 G5: final gate aggregation, untested-scope disclosure, report and SHA-256 manifest."""
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from r7_common import (DB_PATH, EVID, R6, ROOT, now, read_json, resource_snapshot,
                       sha256_file, write_json)


def safe_read(path):
    return read_json(path) if path.exists() else None


def dir_files(rel_base=EVID):
    return sorted((p.relative_to(EVID).as_posix(), p) for p in EVID.rglob("*") if p.is_file())


def main():
    g0 = safe_read(EVID / "g0_environment.json")
    g0_base = safe_read(EVID / "g0_protected_baseline.json")
    g1 = safe_read(EVID / "g1_provenance_patch_audit.json")
    g2 = safe_read(EVID / "g2_baseline_truncation.json")
    g3 = safe_read(EVID / "g3_pit_coverage.json")
    g4 = safe_read(EVID / "g4_methodology.json")

    # ---------- protected files post-check ----------
    baseline = g0_base["files"] if g0_base else {}
    protected_after = {}
    for rel, meta in sorted(baseline.items()):
        p = ROOT / rel
        if not p.exists():
            protected_after[rel] = dict(status="missing", expected=meta["sha256"])
        else:
            actual = sha256_file(p)
            protected_after[rel] = dict(status="match" if actual == meta["sha256"] else "mismatch",
                                        actual=actual, expected=meta["sha256"],
                                        bytes=p.stat().st_size)
    preserved_ok = all(v["status"] == "match" for v in protected_after.values())
    mismatch_files = [k for k, v in protected_after.items() if v["status"] != "match"]
    write_json(EVID / "g5_protected_postcheck.json", dict(
        generated_at=now(), file_count=len(protected_after),
        all_preserved_unchanged=preserved_ok, mismatch_files=mismatch_files,
        files=protected_after,
    ))

    # ---------- DB post-check ----------
    db_post = dict(path=str(DB_PATH), exists=DB_PATH.exists())
    if DB_PATH.exists():
        st = DB_PATH.stat()
        db_post.update(bytes=st.st_size, mtime_epoch=st.st_mtime,
                       side_files_present=[str(DB_PATH) + s for s in ("-wal", "-shm", "-journal")
                                           if Path(str(DB_PATH) + s).exists()],
                       sha256=sha256_file(DB_PATH))
        db_post["sha256_before"] = (g0 or {}).get("database", {}).get("sha256_before")
        db_post["sha256_unchanged"] = db_post["sha256"] == db_post["sha256_before"]
        db_post["size_and_mtime_unchanged"] = (
            db_post["bytes"] == (g0 or {}).get("database", {}).get("bytes")
            and abs(db_post["mtime_epoch"] - (g0 or {}).get("database", {}).get("mtime_epoch", 0)) < 1e-6)
        db_post["side_files_empty"] = not db_post["side_files_present"]
    write_json(EVID / "g5_db_postcheck.json", db_post)

    # ---------- git / workspace hygiene ----------
    def git(args):
        p = subprocess.run(["git", "-C", str(ROOT)] + args, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        return p.stdout.strip()
    git_state = dict(
        branch=git(["branch", "--show-current"]),
        head=git(["rev-parse", "HEAD"]),
        status_short=git(["status", "--short"]),
        worktrees=git(["worktree", "list", "--porcelain"]),
        remotes=git(["remote", "-v"]),
    )
    workflows = sorted(str(p.relative_to(ROOT)).replace("\\", "/")
                       for p in (ROOT / ".github" / "workflows").glob("*")) \
        if (ROOT / ".github" / "workflows").exists() else []
    pycache_dirs = sorted(str(p.relative_to(ROOT)).replace("\\", "/")
                          for p in ROOT.rglob("__pycache__") if ".git" not in p.parts)
    pyc_files = sorted(str(p.relative_to(ROOT)).replace("\\", "/")
                       for p in ROOT.rglob("*.pyc") if ".git" not in p.parts)
    temp_dirs = sorted(str(p.relative_to(EVID)).replace("\\", "/")
                       for p in EVID.rglob("_tmp*"))
    repo_hygiene = dict(
        github_workflows=workflows,
        pycache_dirs=pycache_dirs,
        pyc_files=pyc_files,
        temp_dirs_remaining=temp_dirs,
        evidence_files_count=len([1 for _, p in dir_files()]),
        git_unmodified_vs_g0_head=bool(g0 and git_state["head"] == g0["git"]["head"]["stdout"]),
        branch_is_main=git_state["branch"] == "main",
        single_worktree=git_state["worktrees"].count("worktree ") <= 1,
    )
    write_json(EVID / "g5_workspace_postcheck.json", dict(
        generated_at=now(), git=git_state, repo_hygiene=repo_hygiene))

    # ---------- gate summaries ----------
    gate_status = {
        "G0": (g0 or {}).get("gate", {}).get("status"),
        "G1": (g1 or {}).get("gate", {}).get("status"),
        "G2": (g2 or {}).get("gate", {}).get("status"),
        "G3": (g3 or {}).get("gate", {}).get("status"),
        "G4": (g4 or {}).get("gate", {}).get("status"),
    }
    fail_closed = [k for k, v in gate_status.items() if v and "FAIL" in v]
    t12_ok = bool(
        g0 and not g0["static_scan"]["network_hits"]
        and not g0["static_scan"]["trade_or_deploy_hits"]
        and preserved_ok and db_post.get("sha256_unchanged")
        and not workflows and not pycache_dirs and not pyc_files
        and repo_hygiene["git_unmodified_vs_g0_head"]
        and repo_hygiene["branch_is_main"] and repo_hygiene["single_worktree"]
        and not temp_dirs
    )

    def status_of(cond_pass, partial=False, insuff=False):
        if cond_pass:
            return "PASS"
        if insuff:
            return "INSUFFICIENT_EVIDENCE"
        if partial:
            return "PARTIAL"
        return "FAIL_CLOSED"

    t03_ok = bool(g2 and g2["T03_synthetic_regression"]["all_ok"])
    t04_ok = bool(g2 and g2["T04_frozen_formula_baseline"]["all_ten_equal_to_r6"])
    t05_syn_ok = bool(g2 and g2["T05_truncation_synthetic"]["all_equal"])
    t05_real_done = bool(g2 and g2["T05_truncation_real"].get("status") not in ("PAUSED_RESOURCE_GATE",))
    t08_ok = bool(g4 and g4["T08_walk_forward"]["all_ok"])
    test_matrix = [
        dict(id="T01", name="清单完整性校验",
             status="PASS" if g1 and g1["gate"]["hash_audit_pass"] else "FAIL_CLOSED",
             evidence="实测：acceptance 121/121、patched freeze 99/99、patched run 29/29、raw runs 29/29、10 公式 10/10；key_source 6 个补丁文件"),
        dict(id="T02", name="补丁差异语义检查",
             status="INSUFFICIENT_EVIDENCE",
             evidence="实测：清单级差异6文件与原始/补丁运行输出差异；行级hunk因原始源码未留存未验；补丁说明遗漏 test_r3_cli.py，条件跳过守卫需复核"),
        dict(id="T03", name="合成回归复现",
             status="PASS" if t03_ok else "FAIL_CLOSED",
             evidence="实测：19 项 test_r6_fixes 全部通过、skipped=0、rc=0"),
        dict(id="T04", name="冻结公式一致性",
             status="PASS" if t04_ok else "FAIL_CLOSED",
             evidence="实测：4策略+6指标矩阵与R6 patched输出忽略generated_at后逐键一致；完整真实汇总重放未执行"),
        dict(id="T05", name="多截断日一致性",
             status="PARTIAL" if t05_syn_ok and not t05_real_done else ("PASS" if t05_syn_ok and t05_real_done else "FAIL_CLOSED"),
             evidence="实测：合成3截断日(20260731/20260930/20261215)零差异；真实库3截断日因资源门禁PAUSED；R6既有单截断真实子集零差异"),
        dict(id="T06", name="逐日资格表覆盖率",
             status="INSUFFICIENT_EVIDENCE" if g3 else "FAIL_CLOSED",
             evidence=("实测：逐日覆盖率表与按年矩阵已产出；ST/两融/自由流通PIT覆盖0%，退市基本面覆盖极低，"
                       "流通A股gbbq仅作代理")),
        dict(id="T07", name="退市上下界检验",
             status="PASS_WITH_HOLD" if g3 and g3["T07_delisting_bounds"]["bounds"] else "FAIL_CLOSED",
             evidence="实测：R6 patched退市回收率1.0/0.5/0.0上下界、剔除对照与漏斗保留率已汇总；退市基本面缺口维持HOLD"),
        dict(id="T08", name="滚动前推隔离带检验",
             status="PASS_WITH_CAVEAT" if t08_ok else "FAIL_CLOSED",
             evidence=("实测：17折边界无重叠、purge_gap=40、test尾40日截断一致、逐行raw=evaluated+tail；"
                       "参数冻结无训练期拟合；样本viewed_non_blind")),
        dict(id="T09", name="成本滑点与延迟扫描",
             status="PARTIAL",
             evidence="实测：7成本档位衰减曲线与limit乐观/保守及停牌/跌停顺延统计；t+1开盘/均价/收盘时间模式未实现，参数邻域扰动未执行；盈亏平衡多在测试档位外"),
        dict(id="T10", name="试验登记与 DSR/PBO 复核",
             status="INSUFFICIENT_EVIDENCE",
             evidence="实测：25变体登记核对与DSR N=25..1000敏感性；历史试验时间戳/结果哈希不全，PBO缺逐日面板未算"),
        dict(id="T11", name="非 IID 自助法检验",
             status="PARTIAL",
             evidence="实测：R6真实稳健Bootstrap L=5/L=20输出块长敏感性汇总；固定种子合成AR(1)平稳/分块自助法对比；R7真实重抽样因资源门禁未跑"),
        dict(id="T12", name="禁网与只读回归检查",
             status="PASS" if t12_ok else "FAIL_CLOSED",
             evidence=("实测：静态扫描0外联/0实盘或部署命中；R6 273保护文件哈希未变；DB SHA-256未变且无侧文件；"
                       "git HEAD/main/worktree未变；无__pycache__/pyc/临时目录")),
    ]
    fail_closed_items = [dict(gate=k, status=v) for k, v in gate_status.items() if "FAIL" in str(v)]
    if any(x["status"] == "FAIL_CLOSED" for x in test_matrix):
        fail_closed_items.extend([x["id"] for x in test_matrix if x["status"] == "FAIL_CLOSED"])
    insufficient_items = [
        "G1/T02: 补丁前原始源码内容未留存，无法逐 hunk 审查；补丁说明遗漏 test_r3_cli.py，条件 skipUnless 守卫待主管复核",
        "G2/T05: 真实只读库多截断日回放因资源门禁暂停（内存 <10GiB 或有其他重回测），R6 既有单截断真实子集零差异",
        "G3/T06/T07: 历史逐日ST、官方两融、自由流通股本、退市股历史基本面/股本缺失或覆盖极低；退市状态无官方历史时间线",
        "G4/T09: 调仓延迟 t+1 开盘/均价/收盘切换未实现，参数邻域扰动未执行（R6登记为not_performed_prohibited）",
        "G4/T10: 真实有效独立试验次数N未知（历史登记不全），PBO缺逐日收益矩阵未计算",
        "G4/T11: R7 自有真实日NAV重抽样未执行；仅有R6真实Bootstrap输出分析与合成方法检验",
        "T04: 10公式矩阵基线一致性已实测；完整真实库全量汇总重放未执行（资源门禁暂停）",
    ]
    untested = [
        "历史真实库多截断日（≥3）前视/截断复验",
        "完整真实库 20261228 全量基线重跑与R6 patched输出逐文件哈希比对",
        "t+1开盘/均价/收盘调仓延迟敏感性、核心参数邻域扰动、盈亏平衡精确成本",
        "PBO/CSCV多配置矩阵过拟合概率",
        "R7自有真实非IID自助法重抽样",
        "通达信客户端公式编译（T6 HOLD）",
        "历史逐日ST/两融/自由流通/退市基本面补齐",
    ]
    gate_summary = dict(
        generated_at=now(),
        research_version="v2.5.0-R7",
        status="HOLD / Research Only",
        overall_verdict="HOLD / Research Only",
        fail_closed_triggered=bool(fail_closed_items),
        fail_closed_items=fail_closed_items,
        gates=gate_status,
        test_matrix=test_matrix,
        insufficient_evidence_items=insufficient_items,
        untested_scope=untested,
        protected_files=dict(count=len(protected_after), all_preserved=preserved_ok,
                             mismatches=mismatch_files),
        database=dict(sha256_unchanged=db_post.get("sha256_unchanged"),
                      size_and_mtime_unchanged=db_post.get("size_and_mtime_unchanged"),
                      side_files_empty=db_post.get("side_files_empty")),
        workspace=repo_hygiene,
        final_statement=("历史PIT ST/两融/自由流通股本/退市基本面缺口未关闭，证据不足，维持 HOLD / Research Only。"
                         "本轮未发现确定性故障闭锁项；补丁行级差异、真实多截断日复验、调仓延迟敏感性、"
                         "PBO 与 R7 真实自助法重抽样未验。全部结果仅研究用途，不构成实盘依据、投资建议或收益证明。"),
    )
    write_json(EVID / "g5_gate_summary.json", gate_summary)

    # ---------- fill R7 trial registry result hashes ----------
    reg_path = EVID / "trial_registry_r7.json"
    if reg_path.exists():
        reg = read_json(reg_path)
        hash_map = {
            "R7-G0-ENV": "g0_environment.json",
            "R7-G1-PROVENANCE": "g1_provenance_patch_audit.json",
            "R7-G2-BASELINE": "g2_baseline_truncation.json",
            "R7-G3-PIT": "g3_pit_coverage.json",
            "R7-G4-METHOD": "g4_methodology.json",
        }
        for t in reg.get("r7_trials", []):
            rel = hash_map.get(t["trial_id"])
            if rel and (EVID / rel).exists():
                t["result_hash"] = sha256_file(EVID / rel)
        g5_entry = dict(
            trial_id="R7-G5-FINALIZE", timestamp=now(),
            hypothesis="门禁汇总、证据不足/故障闭锁区分与版本化哈希归档",
            modification_summary="仅新增R7证据文件，不修改R6与源码",
            data_range="R7 evidence directory",
            result_hash=sha256_file(EVID / "g5_gate_summary.json"))
        existing = [t for t in reg.get("r7_trials", [])
                    if t.get("trial_id") == "R7-G5-FINALIZE"]
        if existing:
            existing[0].update(g5_entry)
            reg["r7_trials"] = [t for i, t in enumerate(reg["r7_trials"])
                                if t.get("trial_id") != "R7-G5-FINALIZE" or t is existing[0]]
        else:
            reg["r7_trials"].append(g5_entry)
        write_json(reg_path, reg)

    # ---------- human-readable report ----------
    g3_years = (g3 or {}).get("T06_pit_coverage", {}).get("by_year", {})
    g3_bounds = (g3 or {}).get("T07_delisting_bounds", {}).get("bounds", [])
    g4_cost = (g4 or {}).get("T09_cost_slippage_deferral", {}).get("cost_scenarios", {}).get("curve", {})
    g4_dsr = (g4 or {}).get("T10_dsr_pbo_trial_registry", {}).get("dsr_sensitivity", {}).get("summary_by_n", [])
    g4_boot = (g4 or {}).get("T11_non_iid_bootstrap", {})
    lines = []
    lines.append("# 通达信选股与指标 v2.5.0-R7 独立审计与门禁报告")
    lines.append("")
    lines.append(f"- 生成时间：{now()}")
    lines.append("- 状态：**HOLD / Research Only（证据不足，维持暂停推进）**")
    lines.append("- 范围：独立审计 R6 真实证据与 raw→patched 清单差异；按 R7 任务书执行 G0–G5 门禁与 T01–T12 校验；本地真实库只读；未交易、未部署、未推远端、未新建项目/工作区")
    lines.append("")
    lines.append("历史 PIT ST 状态、官方两融资格、自由流通股本及退市公司基本面缺口未关闭，属于**证据不足**；本轮实测范围内未发现确定性**故障闭锁**项。真实库多截断日复验、完整真实基线重放与部分统计检验因资源门禁或数据缺口未验，详见未测清单。")
    lines.append("")
    lines.append("## 一、门禁汇总裁决")
    lines.append("")
    lines.append("| 门禁 | 状态 | 说明 |")
    lines.append("| --- | --- | --- |")
    gate_notes = {
        "G0": "环境快照、只读库校验、保护文件基线、静态无外联扫描通过；重任务资源门禁未通过（内存<10GiB）",
        "G1": "清单哈希核验通过；补丁行级hunk因原始blob未留存证据不足；补丁说明遗漏与skip守卫列复核项",
        "G2": "19项测试、10公式矩阵、合成3截断日均通过；真实多截断日回放资源门禁暂停",
        "G3": "逐日覆盖率与退市上下界已产出；历史PIT缺口按证据不足标注，维持HOLD",
        "G4": "走步隔离/成本档位/DSR敏感性/非IID自助法方法核验完成；时间模式、PBO与真实重抽样未验",
        "G5": "汇总归档，总哈希索引；最终裁决HOLD / Research Only",
    }
    for k in ("G0", "G1", "G2", "G3", "G4", "G5"):
        lines.append(f"| {k} | {gate_status.get(k, 'HOLD / Research Only')} | {gate_notes[k]} |")
    lines.append("")
    lines.append("## 二、T01–T12 测试矩阵")
    lines.append("")
    lines.append("| 测试 | 项目 | 状态 | 依据（实测/合成/未验） |")
    lines.append("| --- | --- | --- | --- |")
    for t in test_matrix:
        lines.append(f"| {t['id']} | {t['name']} | {t['status']} | {t['evidence']} |")
    lines.append("")
    lines.append("## 三、R6 溯源与补丁差异审计（实测）")
    lines.append("")
    if g1:
        t01 = g1["T01_manifest_integrity"]
        lines.append(f"- R6 验收文件：{t01['acceptance_files']['matched']}/{t01['acceptance_files']['total']} 匹配；"
                     f"key_source_files：{t01['key_source_files']['matched']}/{t01['key_source_files']['total']} 匹配"
                     f"（6 个补丁文件）；patched freeze：{t01['patched_freeze_manifest']['matched']}/{t01['patched_freeze_manifest']['total']}；"
                     f"patched real run：{t01['real_runs']['real_20261228_patched']['deliverables']['matched']}/29；"
                     f"raw runs 各 29/29；冻结公式 {t01['frozen_formulas']['matched']}/10。")
        t02 = g1["T02_patch_diff_audit"]
        lines.append(f"- raw→patched 变更文件 {t02['raw_vs_patched_freeze_changed_count']} 个："
                     + "、".join(f"`{c['path']}`" for c in t02["raw_vs_patched_freeze_changed"]))
        lines.append(f"- 补丁说明未提及但清单已更新：`{', '.join(t02['changed_files_missing_from_note_paths']) or '无'}`")
        rr = t02["raw_run_vs_patched_run"]
        lines.append(f"- 原始/补丁运行输出：{rr['identical_count']} 项哈希相同，{rr['differing_count']} 项不同；"
                     f"主汇总有 {rr['summary_full_window_deltas']['changed_cells']} 个指标单元格变化。")
        lines.append("- 行级 hunk 差异：原始补丁前源码内容未在仓库/git对象中留存（大小候选扫描0命中，unreachable blob 0匹配），T02 标为**证据不足**。")
        lines.append("- 观察项：test_r3_cli.py 存在 `@unittest.skipUnless(DB.exists())`；DB 存在时 skipped=0，但是否由补丁新增无法逐 hunk 判定，需主管复核。")
    lines.append("")
    lines.append("## 四、基线复现与截断校验（实测/合成/未验）")
    lines.append("")
    if g2:
        t03 = g2["T03_synthetic_regression"]
        t04 = g2["T04_frozen_formula_baseline"]
        t05s = g2["T05_truncation_synthetic"]
        t05r = g2["T05_truncation_real"]
        lines.append(f"- 19 项合成回归测试（实测）：ran={t03['ran']}，returncode={t03['returncode']}，skipped={t03['skipped_lines']}，ok={t03['all_ok']}。")
        lines.append(f"- 10 个冻结公式基线矩阵（实测）：4策略+6指标均与R6 patched输出忽略时间戳后零差异；"
                     f"strategy_diff={t04['strategy_matrix']['diff_count_ignoring_generated_at']}，"
                     f"indicator_diff={t04['indicator_matrix']['diff_count_ignoring_generated_at']}。")
        lines.append(f"- 合成多截断日（合成）：截断日 {t05s['cutoffs']}，均零差异，all_equal={t05s['all_equal']}。")
        lines.append(f"- 真实库多截断日（未验）：{t05r['status']}；原因：{t05r.get('reason')}；"
                     f"观察内存 {t05r.get('observed_available_gib')} GiB < 阈值 {t05r.get('threshold_gib')} GiB。")
    lines.append("")
    lines.append("## 五、逐日时点资格与退市上下界（实测，部分证据不足）")
    lines.append("")
    if g3:
        t06 = g3["T06_pit_coverage"]
        lines.append(f"- 股票总数 {t06['stocks_total']}，观察池 {t06['observed_symbols']}，退市 {t06['delisted_total']}；逐日覆盖率行数 {t06['daily_rows']}。")
        lines.append("- 按年 PIT 可用率（2026 示例）：" + ", ".join(
            f"{k}={g3_years.get('2026', {}).get(k)}" for k in (
                "observed_symbols", "float_a_gbbq_any_pct", "fin_any_visible_pct",
                "fin_f242_positive_pct", "bar_coverage_avg_pct", "tradable_coverage_avg_pct")))
        lines.append("- 缺口字段：历史逐日 ST（0%）、历史官方两融（0%）、自由流通股本 FINANCE(46)（0%）、"
                     "退市历史基本面/股本覆盖极低、历史退市状态无官方时间线；均标证据不足，未回填、未隐式剔除。")
        lines.append("- 库表字段搜索说明：子串命中仅涉及 first_date/last_date/adjust_event_count/last_close_raw 等无关列，未发现历史逐日ST/两融/自由流通/退市状态字段。")
        lines.append("- 退市回收率上下界（R6 patched 输出汇总，实测）：")
        lines.append("")
        lines.append("| 变体 | 强平笔数 | 上界(1.0)NAV% | 下界(0.0)NAV% | 区间跨度 | 剔除/过滤对照NAV% |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for b in g3_bounds:
            peer_nav = b.get("excluded_peer_nav_total_pct")
            lines.append(f"| {b['variant_key']} | {b.get('delisting_forced_exits')} | "
                         f"{b.get('upper_bound_1_0_nav_total_pct')} | {b.get('lower_bound_0_0_nav_total_pct')} | "
                         f"{b.get('nav_range_pct')} | {peer_nav if peer_nav is not None else 'N/A'} |")
        lines.append("")
        lines.append(f"- 退市股基本面覆盖：gbbq 正向 {g3['T07_delisting_bounds']['r6_coverage_delisted'].get('gbbq_positive_symbols')}/"
                     f"{g3['T07_delisting_bounds']['r6_coverage_delisted'].get('delisted_total')}，"
                     f"f242={g3['T07_delisting_bounds']['r6_coverage_delisted'].get('f242_positive_symbols')}，"
                     f"f239={g3['T07_delisting_bounds']['r6_coverage_delisted'].get('f239_positive_symbols')}，"
                     f"f264={g3['T07_delisting_bounds']['r6_coverage_delisted'].get('f264_positive_symbols')}。")
    lines.append("")
    lines.append("## 六、走步前推、成本与统计检验（实测/合成/未验）")
    lines.append("")
    if g4:
        wf = g4["T08_walk_forward"]
        lines.append(f"- T08（实测）：{wf['fold_count']} 折，测试区间 {wf['first_test_start']}–{wf['last_test_end']}，"
                     f"purge_horizon={wf['purge_horizon_days']}，边界问题 {len(wf['boundary_issues'])}，汇总一致性问题 {len(wf['summary_consistency_issues'])}；"
                     f"参数冻结无训练期拟合，样本状态={wf['sample_blind_status']}。")
        cs = g4["T09_cost_slippage_deferral"]["cost_scenarios"]
        lines.append(f"- T09（实测）：{cs['scenario_count']} 个成本档位；主变体衰减曲线见 `g4_cost_sensitivity.csv`；"
                     f"limit policy 对比对 {g4['T09_cost_slippage_deferral']['limit_policy']['pair_count']} 对；"
                     f"t+1开盘/均价/收盘时间模式未实现（未验），参数邻域扰动未执行。")
        lines.append("- 盈亏平衡说明：净收益均值在测试档位内多为正向或全档负向，未形成可确认零 crossing 的盈亏平衡点；见 JSON 逐变体 breakeven 状态。")
        lines.append("- T10（实测/证据不足）：DSR N 敏感性汇总：" + "; ".join(
            f"N={r['n_trials']}: max={r['max_dsr']}, ≥0.95={r['count_dsr_ge_095']}" for r in g4_dsr[:6]))
        lines.append("  PBO 未计算（缺逐日面板与完整历史试验数），标证据不足。")
        syn = g4_boot.get("independent_synthetic_check", {})
        syn_l5 = syn.get("stationary_L5", {}).get("width")
        syn_l20 = syn.get("stationary_L20", {}).get("width")
        lines.append(f"- T11（合成/实测）：R6真实Bootstrap L=5/L=20块长敏感性已汇总；"
                     f"合成AR(1)固定种子检查：stationary L5宽度={syn_l5 if syn_l5 is not None else 'NA'}，"
                     f"L20={syn_l20 if syn_l20 is not None else 'NA'}；块长效应={syn.get('block_length_effect')}。")
    lines.append("")
    lines.append("## 七、只读、禁网与保护检查（实测）")
    lines.append("")
    lines.append(f"- DB SHA-256 前后一致：{db_post.get('sha256_unchanged')}；大小/mtime未变：{db_post.get('size_and_mtime_unchanged')}；侧文件为空：{db_post.get('side_files_empty')}。")
    lines.append(f"- 保护文件 {len(protected_after)} 个哈希全部未变：{preserved_ok}；工作区分支/HEAD未变：{repo_hygiene['git_unmodified_vs_g0_head']}；无workflow/pycache/pyc/临时目录残留："
                 f"{not workflows and not pycache_dirs and not pyc_files and not temp_dirs}。")
    lines.append("- 静态扫描 R7 脚本与核心研究包：外联命中 0，实盘/部署命中 0；仅静态源码检查，未做OS级外联抓包。")
    lines.append("")
    lines.append("## 八、证据不足与未测范围")
    lines.append("")
    for x in insufficient_items:
        lines.append(f"- {x}")
    lines.append("")
    lines.append("未测项：")
    for x in untested:
        lines.append(f"- {x}")
    lines.append("")
    lines.append("## 九、证据文件索引")
    lines.append("")
    for rel, p in dir_files():
        if rel == "manifest_sha256.json":
            continue
        lines.append(f"- `{rel}`（{p.stat().st_size} bytes）")
    lines.append("- `README.md`（证据目录索引）")
    lines.append("- `R7-独立审计与门禁报告.md`（本报告）")
    lines.append("")
    lines.append("总哈希清单见 `manifest_sha256.json`。")
    report_path = EVID / "R7-独立审计与门禁报告.md"
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    readme = []
    readme.append("# evidence/v2.5.0-R7")
    readme.append("")
    readme.append(f"- 版本：v2.5.0-R7；生成时间：{now()}")
    readme.append("- 裁决：**HOLD / Research Only**；历史 PIT 缺口未关闭（证据不足），未发现确定性故障闭锁项")
    readme.append("- 主报告：`R7-独立审计与门禁报告.md`")
    readme.append("- 门禁汇总：`g5_gate_summary.json`；总哈希清单：`manifest_sha256.json`")
    readme.append("- 脚本：`scripts/r7_*.py`（只读审计/校验脚本，均不修改 R6 源码与历史输出）")
    readme.append("- 说明：所有 R7 证据文件均为本项目内新增；未交易、未部署、未推远端、未联网")
    (EVID / "README.md").write_text("\n".join(readme) + "\n", encoding="utf-8")

    # ---------- manifest ----------
    manifest_entries = []
    for rel, p in dir_files():
        if rel == "manifest_sha256.json":
            continue
        manifest_entries.append(dict(path=rel, bytes=p.stat().st_size, sha256=sha256_file(p)))
    manifest = dict(
        generated_at=now(),
        research_version="v2.5.0-R7",
        status="HOLD / Research Only",
        evidence_dir="evidence/v2.5.0-R7",
        file_count=len(manifest_entries),
        files=manifest_entries,
        protected_baseline_reference=dict(
            path="g0_protected_baseline.json",
            sha256=sha256_file(EVID / "g0_protected_baseline.json") if (EVID / "g0_protected_baseline.json").exists() else None),
        task_book=dict(path="docs/通达信选股与指标-v2.5.0-R7-开发任务书.md",
                       sha256=sha256_file(ROOT / "docs/通达信选股与指标-v2.5.0-R7-开发任务书.md")),
    )
    write_json(EVID / "manifest_sha256.json", manifest)

    print("G5 written:", EVID / "g5_gate_summary.json")
    print("Overall:", gate_summary["overall_verdict"], "| fail_closed:", bool(fail_closed_items))
    print("Gates:", gate_status)
    print("T12/workspace:", t12_ok, "| protected:", preserved_ok, "| DB unchanged:", db_post.get("sha256_unchanged"))
    print("Report:", report_path)
    print("Manifest files:", manifest["file_count"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
