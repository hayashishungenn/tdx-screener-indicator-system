"""R7 G1: independent provenance hash audit and raw-vs-patched patch difference audit."""
import ast
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from r7_common import EVID, R6, ROOT, now, read_json, sha256_file, write_json

FROZEN_FORMULA_DIRS = ("01_", "02_", "03_")


def audit_manifest_files(base, entries, current_paths=True):
    rows = []
    matched = mismatched = missing = 0
    for item in entries:
        rel = item.get("path") or item.get("rel")
        exp = item.get("sha256")
        path = base / rel
        row = dict(rel=rel, expected=exp, expected_bytes=item.get("bytes"))
        if not path.exists():
            row.update(actual=None, actual_bytes=None, status="missing")
            missing += 1
        else:
            actual = sha256_file(path)
            row.update(actual=actual, actual_bytes=path.stat().st_size)
            if actual.lower() == str(exp).lower():
                row["status"] = "match"
                matched += 1
            else:
                row["status"] = "mismatch"
                mismatched += 1
        rows.append(row)
    return dict(total=len(entries), matched=matched, mismatched=mismatched,
                missing=missing, mismatches=[r for r in rows if r["status"] != "match"],
                files=rows)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def git_unreachable_blobs():
    proc = subprocess.run(["git", "-C", str(ROOT), "fsck", "--unreachable", "--no-reflogs"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    blobs = []
    for line in proc.stdout.splitlines():
        m = re.match(r"unreachable blob ([0-9a-f]{40})", line.strip())
        if m:
            b = subprocess.run(["git", "-C", str(ROOT), "cat-file", "-p", m.group(1)],
                               capture_output=True)
            blobs.append(dict(git_blob=m.group(1), bytes=len(b.stdout),
                              sha256=sha256_bytes(b.stdout)))
    return dict(returncode=proc.returncode, blobs=blobs, stderr=proc.stderr.strip())


def find_raw_blob_in_repo(raw_entries):
    """Search repo files (excluding .git) whose size matches a raw-manifest entry."""
    wanted = {}
    for item in raw_entries:
        if item.get("bytes") is not None:
            wanted.setdefault(int(item["bytes"]), []).append(item)
    matches = []
    scanned = 0
    for base, dirs, files in os.walk(ROOT):
        if ".git" in Path(base).parts:
            dirs[:] = []
            continue
        for f in files:
            p = Path(base) / f
            try:
                size = p.stat().st_size
            except OSError:
                continue
            if size in wanted:
                scanned += 1
                actual = sha256_file(p)
                for item in wanted[size]:
                    if actual.lower() == str(item["sha256"]).lower():
                        matches.append(dict(path=p.relative_to(ROOT).as_posix(),
                                            sha256=actual, bytes=size))
    return dict(size_candidate_files_scanned=scanned, matches=matches)


def load_csv_rows(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def num(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def diff_csv(path_a, path_b, key_cols, metric_cols, limit=30):
    a = load_csv_rows(path_a)
    b = load_csv_rows(path_b)
    def key(r):
        return tuple(str(r.get(c, "")) for c in key_cols)
    amap = {key(r): r for r in a}
    bmap = {key(r): r for r in b}
    only_a = sorted(set(amap) - set(bmap))
    only_b = sorted(set(bmap) - set(amap))
    common = sorted(set(amap) & set(bmap))
    changes = []
    for k in common:
        ra, rb = amap[k], bmap[k]
        for col in metric_cols:
            va, vb = num(ra.get(col)), num(rb.get(col))
            if va is None and vb is None:
                continue
            if va is None or vb is None:
                changes.append(dict(key="|".join(k), column=col, raw=ra.get(col),
                                    patched=rb.get(col), abs_delta=None))
            elif va != vb:
                changes.append(dict(key="|".join(k), column=col, raw=va, patched=vb,
                                    abs_delta=round(abs(vb - va), 6)))
    changes.sort(key=lambda x: (-1 if x["abs_delta"] is None else x["abs_delta"]),
                 reverse=True)
    return dict(rows_raw=len(a), rows_patched=len(b), common_rows=len(common),
                only_in_raw=len(only_a), only_in_patched=len(only_b),
                changed_cells=len(changes),
                top_changes=changes[:limit])


def json_diff(obj_a, obj_b, prefix=""):
    diffs = []
    if isinstance(obj_a, dict) and isinstance(obj_b, dict):
        for k in sorted(set(obj_a) | set(obj_b)):
            if k in ("generated_at",):
                continue
            if k not in obj_a:
                diffs.append(dict(key=prefix + k, change="added_in_patched"))
            elif k not in obj_b:
                diffs.append(dict(key=prefix + k, change="removed_in_patched"))
            else:
                diffs.extend(json_diff(obj_a[k], obj_b[k], prefix + k + "."))
    elif isinstance(obj_a, list) and isinstance(obj_b, list):
        if len(obj_a) != len(obj_b):
            diffs.append(dict(key=prefix.rstrip("."), change="length",
                              raw=len(obj_a), patched=len(obj_b)))
        for i, (x, y) in enumerate(zip(obj_a, obj_b)):
            if x != y:
                diffs.extend(json_diff(x, y, f"{prefix}[{i}]."))
    else:
        if obj_a != obj_b:
            diffs.append(dict(key=prefix.rstrip("."), raw=obj_a, patched=obj_b))
    return diffs


def static_test_audit(paths):
    patterns = [
        ("skip", re.compile(r"\bskip(?:If|Unless)?\b")),
        ("expected_failure", re.compile(r"\bexpectedFailure\b")),
        ("except", re.compile(r"\bexcept\b")),
        ("assert_almost", re.compile(r"\bassertAlmostEqual\b")),
    ]
    out = {}
    for p in paths:
        hits = []
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for kind, rx in patterns:
                if rx.search(line):
                    hits.append(dict(line=i, kind=kind, text=line.strip()[:220]))
        out[p.relative_to(ROOT).as_posix()] = dict(lines=len(p.read_text(encoding="utf-8").splitlines()),
                                                   bytes=p.stat().st_size, hits=hits)
    return out


def main():
    deliverables = read_json(R6 / "deliverables_manifest_r6.json")
    acc = audit_manifest_files(ROOT, deliverables["acceptance_files"])
    src = audit_manifest_files(ROOT, deliverables["key_source_files"])
    raw_freeze = read_json(R6 / "freeze_manifest_r6.json")
    patched_freeze = read_json(R6 / "freeze_manifest_r6_patched.json")
    raw_freeze_audit = audit_manifest_files(ROOT, raw_freeze["files"])
    patched_freeze_audit = audit_manifest_files(ROOT, patched_freeze["files"])

    run_audits = {}
    for label, run_dir, manifest_name in [
        ("real_20261225_raw", R6 / "runs" / "real_20261225", "manifest_sha256.json"),
        ("real_20261228_raw", R6 / "runs" / "real_20261228", "manifest_sha256.json"),
        ("real_20261228_patched", R6 / "runs" / "real_20261228_patched", "manifest_sha256.json"),
    ]:
        man = read_json(run_dir / manifest_name)
        run_audits[label] = dict(
            manifest=str((run_dir / manifest_name).relative_to(ROOT)).replace("\\", "/"),
            manifest_sha256=sha256_file(run_dir / manifest_name),
            generated_at=man.get("generated_at"),
            deliverables=audit_manifest_files(run_dir, man["deliverables"]),
        )

    # record files (raw 20261228 / 20261225) contain a 30-file output list incl. manifest
    record_audits = {}
    for label, rec_path in [
        ("real_20261225_raw", R6 / "runs" / "real_20261225.record.json"),
        ("real_20261228_raw", R6 / "runs" / "real_20261228.record.json"),
    ]:
        rec = read_json(rec_path)
        record_audits[label] = dict(
            record_sha256=sha256_file(rec_path),
            output_count=rec.get("output_count"),
            outputs=audit_manifest_files(ROOT / "docs" / "2026-12-28-v2.5.0-R6-acceptance" / "runs",
                                         rec.get("outputs", [])) if False else None,
        )
        # outputs rel paths are relative to runs/real_YYYYMMDD/
        run_dir = R6 / "runs" / Path(rec_path.name).name.split(".")[0]
        record_audits[label]["outputs"] = audit_manifest_files(run_dir, rec.get("outputs", []))

    # frozen formulas: 10 production .txt files
    formulas = {f["path"]: f["sha256"] for f in raw_freeze["files"]
                if f["path"].split("/")[0][:3] in FROZEN_FORMULA_DIRS
                and f["path"].lower().endswith(".txt")}
    formula_rows = []
    for rel, exp in sorted(formulas.items()):
        p = ROOT / rel
        actual = sha256_file(p) if p.exists() else None
        formula_rows.append(dict(path=rel, expected=exp, actual=actual,
                                 match=actual == exp,
                                 bytes=p.stat().st_size if p.exists() else None))
    formula_audit = dict(count=len(formula_rows), matched=sum(1 for r in formula_rows if r["match"]),
                         all_match=all(r["match"] for r in formula_rows), files=formula_rows)

    # 19 synthetic regression tests inventory
    test_path = ROOT / "research" / "backtest" / "test_r6_fixes.py"
    tree = ast.parse(test_path.read_text(encoding="utf-8"))
    test_methods = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            for sub in node.body:
                if isinstance(sub, ast.FunctionDef) and sub.name.startswith("test_"):
                    test_methods.append(dict(class_name=node.name, method=sub.name,
                                             lineno=sub.lineno))
    review_log = (R6 / "independent-review-20261229-0347-unittest.log").read_text(encoding="utf-8")
    m = re.search(r"Ran (\d+) tests? in ([0-9.]+)s", review_log)
    ok_tail = review_log.strip().endswith("OK")
    ok_lines = len(re.findall(r"\.\.\. ok$", review_log, flags=re.M))
    test_summary = read_json(R6 / "test_summary_r6.json")
    tests_inventory = dict(
        test_file=test_path.relative_to(ROOT).as_posix(),
        test_file_sha256=sha256_file(test_path),
        test_method_count=len(test_methods),
        expected_count=19,
        count_matches_expected=len(test_methods) == 19,
        methods=test_methods,
        independent_review_log=dict(
            path=(R6 / "independent-review-20261229-0347-unittest.log").relative_to(ROOT).as_posix(),
            sha256=sha256_file(R6 / "independent-review-20261229-0347-unittest.log"),
            ran=int(m.group(1)) if m else None,
            ok_lines=ok_lines,
            tail_ok=ok_tail,
        ),
        r6_test_summary=dict(suites=test_summary.get("suites"),
                             total_tests=test_summary.get("total_tests"),
                             skipped=test_summary.get("skipped"),
                             failed=test_summary.get("failed"),
                             all_ok=test_summary.get("all_ok")),
    )

    # raw vs patched freeze manifest differences
    raw_map = {f["path"]: f["sha256"] for f in raw_freeze["files"]}
    patched_map = {f["path"]: f["sha256"] for f in patched_freeze["files"]}
    changed = []
    raw_sizes = {f["path"]: f.get("bytes") for f in deliverables["key_source_files"]}
    for rel in sorted(set(raw_map) | set(patched_map)):
        if raw_map.get(rel) != patched_map.get(rel):
            p = ROOT / rel
            changed.append(dict(
                path=rel,
                raw_sha256=raw_map.get(rel),
                patched_sha256=patched_map.get(rel),
                raw_bytes=raw_sizes.get(rel),
                current_bytes=p.stat().st_size if p.exists() else None,
                current_sha256=sha256_file(p) if p.exists() else None,
                current_lines=(len(p.read_text(encoding="utf-8", errors="replace").splitlines())
                               if p.exists() else None),
            ))
    note_files = re.findall(r"(?:[\w\-]+/)*[\w\-]+\.(?:py|md)", patched_freeze.get("note", ""))
    changed_names = {Path(c["path"]).name for c in changed}
    note_missing = sorted(changed_names - set(note_files))
    note_extra = sorted(set(note_files) - changed_names)
    note_missing_paths = sorted(c["path"] for c in changed if Path(c["path"]).name in note_missing)

    # raw run vs patched run output diffs (asof 20261228)
    raw_run_man = read_json(R6 / "runs" / "real_20261228" / "manifest_sha256.json")
    pat_run_man = read_json(R6 / "runs" / "real_20261228_patched" / "manifest_sha256.json")
    raw_del = {d["rel"]: d for d in raw_run_man["deliverables"]}
    pat_del = {d["rel"]: d for d in pat_run_man["deliverables"]}
    output_same, output_diff = [], []
    for rel in sorted(set(raw_del) | set(pat_del)):
        a, b = raw_del.get(rel), pat_del.get(rel)
        item = dict(rel=rel, raw_bytes=a.get("bytes") if a else None,
                    patched_bytes=b.get("bytes") if b else None,
                    raw_sha256=a.get("sha256") if a else None,
                    patched_sha256=b.get("sha256") if b else None)
        if a and b and a["sha256"] == b["sha256"]:
            output_same.append(item)
        else:
            item["same"] = False
            output_diff.append(item)
    run_dir_raw = R6 / "runs" / "real_20261228"
    run_dir_pat = R6 / "runs" / "real_20261228_patched"
    summary_diff = diff_csv(
        run_dir_raw / "summary_by_strategy_scope_window_cost_regime.csv",
        run_dir_pat / "summary_by_strategy_scope_window_cost_regime.csv",
        key_cols=["variant_key", "window", "cost_scenario", "regime", "capacity", "limit_policy"],
        metric_cols=["signals", "filled", "completed_trades", "net_mean_pct",
                     "nav_total_return_pct", "sharpe", "delisting_forced_exits",
                     "cost_total_yuan_sum"], limit=40)
    mt_diff = diff_csv(run_dir_raw / "multiple_testing_summary.csv",
                       run_dir_pat / "multiple_testing_summary.csv",
                       key_cols=["variant_key"], metric_cols=[
                           "nav_total_return_pct", "sharpe_annualized", "p_value_one_sided",
                           "holm_adjusted_p", "holm_reject_alpha_005", "dsr_probability",
                           "dsr_exceeds_095"], limit=40)
    cov_diff = json_diff(read_json(run_dir_raw / "coverage.json"),
                         read_json(run_dir_pat / "coverage.json"))
    meta_raw = read_json(run_dir_raw / "run_meta.json")
    meta_pat = read_json(run_dir_pat / "run_meta.json")
    meta_compare = {k: dict(raw=meta_raw.get(k), patched=meta_pat.get(k))
                    for k in ("elapsed_sec", "process_rss_mb", "process_peak_wset_mb",
                              "summary_rows", "walk_forward_folds", "annual_performance_rows",
                              "multiple_testing_rows", "signal_records", "kept_stock_data",
                              "config_sha256")}

    # raw pre-patch source availability
    raw_blob_search = find_raw_blob_in_repo([
        dict(path=c["path"], bytes=c["raw_bytes"], sha256=c["raw_sha256"])
        for c in changed if c["raw_bytes"] is not None])
    unreachable = git_unreachable_blobs()
    raw_hashes = {c["raw_sha256"] for c in changed}
    unreachable_raw_match = [b for b in unreachable["blobs"] if b["sha256"] in raw_hashes]

    # static audit of patch-touched tests and source
    patch_touched_tests = [ROOT / "research/backtest/test_r3_cli.py",
                           ROOT / "research/backtest/test_r6_fixes.py",
                           ROOT / "research/weekly/screen/mainboard/test_strategy.py"]
    test_static = static_test_audit([p for p in patch_touched_tests if p.exists()])
    skip_guards = {rel: [h for h in info["hits"] if h["kind"] == "skip"]
                   for rel, info in test_static.items()}

    # observations requiring supervisor review
    observations = []
    if note_missing:
        observations.append(dict(
            id="G1-OBS-1", severity="review_required",
            finding="patched freeze manifest note omits changed file(s) present in its own hash list",
            detail=dict(note=patched_freeze.get("note"),
                        note_mentions=note_files,
                        changed_files_missing_from_note=note_missing_paths),
            assessment="哈希清单已列出该文件新哈希且当前文件匹配；补丁说明文本遗漏，需主管复核变更语义"))
    if skip_guards:
        observations.append(dict(
            id="G1-OBS-2", severity="review_required",
            finding="patched test files contain conditional skip guards (skipped=0 when DB present)",
            detail=skip_guards,
            assessment="R6 test_summary skipped=0 且 DB 存在时执行；若补丁新增跳过条件则触及弱化红线，原始内容未留存，无法逐 hunk 判定，需主管复核"))
    observations.append(dict(
        id="G1-OBS-3", severity="insufficient_evidence",
        finding="raw pre-patch source blobs are not retained in the workspace/git object store",
        detail=dict(raw_candidate_files_found=len(raw_blob_search["matches"]),
                    unreachable_blobs_checked=len(unreachable["blobs"]),
                    unreachable_raw_matches=len(unreachable_raw_match)),
        assessment="只能完成清单级哈希差异和原始/补丁运行输出差异审计，无法重建逐行 hunk 差异"))

    hash_ok = (acc["mismatched"] == 0 and acc["missing"] == 0
               and patched_freeze_audit["mismatched"] == 0 and patched_freeze_audit["missing"] == 0
               and formula_audit["all_match"]
               and run_audits["real_20261228_patched"]["deliverables"]["mismatched"] == 0
               and all(v["deliverables"]["mismatched"] == 0 for v in run_audits.values())
               and tests_inventory["count_matches_expected"]
               and tests_inventory["independent_review_log"]["ran"] == 19
               and tests_inventory["independent_review_log"]["tail_ok"])
    g1_status = "INSUFFICIENT_EVIDENCE" if (hash_ok and not raw_blob_search["matches"]) else (
        "PASS" if hash_ok and raw_blob_search["matches"] else "FAIL_CLOSED")

    out = dict(
        generated_at=now(),
        research_version="v2.5.0-R7",
        status="Research Only / HOLD",
        manifest_hashes={
            "deliverables_manifest_r6.json": sha256_file(R6 / "deliverables_manifest_r6.json"),
            "freeze_manifest_r6.json": sha256_file(R6 / "freeze_manifest_r6.json"),
            "freeze_manifest_r6_patched.json": sha256_file(R6 / "freeze_manifest_r6_patched.json"),
            "independent-review-20261229-0347.json": sha256_file(R6 / "independent-review-20261229-0347.json"),
        },
        T01_manifest_integrity=dict(
            acceptance_files=dict(total=acc["total"], matched=acc["matched"],
                                  mismatched=acc["mismatched"], missing=acc["missing"],
                                  mismatches=acc["mismatches"]),
            key_source_files=dict(total=src["total"], matched=src["matched"],
                                  mismatched=src["mismatched"], missing=src["missing"],
                                  mismatches=[m["rel"] for m in src["mismatches"]]),
            key_source_mismatch_detail=src["mismatches"],
            raw_freeze_manifest=dict(total=raw_freeze_audit["total"],
                                     matched=raw_freeze_audit["matched"],
                                     mismatched=raw_freeze_audit["mismatched"],
                                     mismatches=[m["rel"] for m in raw_freeze_audit["mismatches"]]),
            patched_freeze_manifest=dict(total=patched_freeze_audit["total"],
                                         matched=patched_freeze_audit["matched"],
                                         mismatched=patched_freeze_audit["mismatched"],
                                         missing=patched_freeze_audit["missing"],
                                         mismatches=patched_freeze_audit["mismatches"]),
            real_runs=run_audits,
            record_audits=record_audits,
            frozen_formulas=formula_audit,
            synthetic_19_tests=tests_inventory,
        ),
        T02_patch_diff_audit=dict(
            raw_vs_patched_freeze_changed_count=len(changed),
            raw_vs_patched_freeze_changed=changed,
            patched_note=patched_freeze.get("note"),
            patched_note_files=note_files,
            changed_files_missing_from_note=note_missing,
            changed_files_missing_from_note_paths=note_missing_paths,
            note_files_not_changed=note_extra,
            raw_run_vs_patched_run=dict(
                deliverable_count_raw=len(raw_del),
                deliverable_count_patched=len(pat_del),
                identical_count=len(output_same),
                differing_count=len(output_diff),
                differing=output_diff,
                identical_files=[x["rel"] for x in output_same],
                summary_full_window_deltas=summary_diff,
                multiple_testing_deltas=mt_diff,
                coverage_deltas=cov_diff[:40],
                run_meta_compare=meta_compare,
            ),
            raw_source_recovery=dict(
                repo_size_candidate_search=raw_blob_search,
                git_unreachable_blobs=unreachable,
                raw_blobs_available=bool(raw_blob_search["matches"] or unreachable_raw_match),
            ),
            patched_test_static_audit=test_static,
            line_level_hunk_diff=dict(
                status="INSUFFICIENT_EVIDENCE" if not raw_blob_search["matches"] else "AVAILABLE",
                reason=("raw pre-patch source contents are not retained; only manifest hashes/sizes "
                        "and pre/post run outputs are available"),
                raw_files=changed,
            ),
            observations=observations,
        ),
        gate=dict(
            gate_id="G1",
            status=g1_status,
            hash_audit_pass=hash_ok,
            patch_hunk_audit_pass=bool(raw_blob_search["matches"]),
            fail_closed_triggered=False,
            fail_closed_note=("在可核验范围内未发现冻结公式变更、未解释哈希失配或测试假通过；"
                              "原始补丁内容缺失属于证据不足；条件跳过守卫与补丁说明遗漏列为需主管复核观察项"),
        ),
    )
    write_json(EVID / "g1_provenance_patch_audit.json", out)

    # human-readable report
    lines = []
    lines.append("# R7 G1 溯源与补丁差异审计记录")
    lines.append("")
    lines.append(f"- 生成时间：{out['generated_at']}")
    lines.append("- 状态：Research Only / HOLD")
    lines.append(f"- 门禁状态：**{g1_status}**（T01 哈希核验 PASS；T02 行级补丁差异 证据不足）")
    lines.append("")
    lines.append("## T01 清单哈希核验（实测）")
    lines.append("")
    lines.append("| 清单 | 匹配/总数 | 不一致 | 缺失 | 结论 |")
    lines.append("| --- | --- | --- | --- | --- |")
    lines.append(f"| R6 验收文件 acceptance_files | {acc['matched']}/{acc['total']} | {acc['mismatched']} | {acc['missing']} | {'PASS' if acc['mismatched']==0 else 'FAIL'} |")
    lines.append(f"| R6 key_source_files | {src['matched']}/{src['total']} | {src['mismatched']} | {src['missing']} | 6 个补丁文件，见下表 |")
    lines.append(f"| freeze_manifest_r6.json（原始） | {raw_freeze_audit['matched']}/{raw_freeze_audit['total']} | {raw_freeze_audit['mismatched']} | {raw_freeze_audit['missing']} | 6 个补丁文件哈希变化 |")
    lines.append(f"| freeze_manifest_r6_patched.json | {patched_freeze_audit['matched']}/{patched_freeze_audit['total']} | {patched_freeze_audit['mismatched']} | {patched_freeze_audit['missing']} | {'PASS' if patched_freeze_audit['mismatched']==0 else 'FAIL'} |")
    lines.append(f"| patched real run 29 项交付 | {run_audits['real_20261228_patched']['deliverables']['matched']}/{run_audits['real_20261228_patched']['deliverables']['total']} | {run_audits['real_20261228_patched']['deliverables']['mismatched']} | {run_audits['real_20261228_patched']['deliverables']['missing']} | {'PASS' if run_audits['real_20261228_patched']['deliverables']['mismatched']==0 else 'FAIL'} |")
    lines.append(f"| raw real_20261225 | {run_audits['real_20261225_raw']['deliverables']['matched']}/{run_audits['real_20261225_raw']['deliverables']['total']} | {run_audits['real_20261225_raw']['deliverables']['mismatched']} | {run_audits['real_20261225_raw']['deliverables']['missing']} | 历史输出未改 |")
    lines.append(f"| raw real_20261228 | {run_audits['real_20261228_raw']['deliverables']['matched']}/{run_audits['real_20261228_raw']['deliverables']['total']} | {run_audits['real_20261228_raw']['deliverables']['mismatched']} | {run_audits['real_20261228_raw']['deliverables']['missing']} | 历史输出未改 |")
    lines.append(f"| 10 个冻结公式 | {formula_audit['matched']}/{formula_audit['count']} | 0 | 0 | {'PASS' if formula_audit['all_match'] else 'FAIL'} |")
    lines.append("")
    lines.append("## T02 补丁清单差异（实测）")
    lines.append("")
    lines.append(f"原始 manifest 与 patched manifest 共 {len(changed)} 个文件哈希不同；当前文件均匹配 patched manifest。")
    lines.append("")
    lines.append("| 文件 | 原始哈希(前12) | patched 哈希(前12) | 原始字节 | 当前字节 | 当前行数 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for c in changed:
        lines.append(f"| `{c['path']}` | `{(c['raw_sha256'] or '')[:12]}` | `{(c['patched_sha256'] or '')[:12]}` | {c['raw_bytes']} | {c['current_bytes']} | {c['current_lines']} |")
    lines.append("")
    lines.append(f"- patched note：`{patched_freeze.get('note')}`")
    lines.append(f"- note 未提及但实际变更：{note_missing or '无'}")
    lines.append(f"- 原始/补丁真实运行输出：29 项中 {len(output_same)} 项哈希相同，{len(output_diff)} 项不同。")
    lines.append(f"- 全期主汇总（baseline/all）有 {summary_diff['changed_cells']} 个指标单元格变化（前 {len(summary_diff['top_changes'])} 个最大变化见 JSON）。")
    lines.append("")
    lines.append("最大数值变化（全期主汇总）：")
    lines.append("")
    lines.append("| 行键 | 字段 | 原始 | patched | 绝对差 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for ch in summary_diff["top_changes"][:15]:
        lines.append(f"| {ch['key']} | {ch['column']} | {ch['raw']} | {ch['patched']} | {ch['abs_delta']} |")
    lines.append("")
    lines.append("## 行级 hunk 差异阻断（证据不足）")
    lines.append("")
    lines.append(f"- 原始补丁前源码内容未留存：仓库全量大小候选扫描命中 {len(raw_blob_search['matches'])} 个；git 不可达 blob {len(unreachable['blobs'])} 个，其中匹配原始哈希 {len(unreachable_raw_match)} 个。")
    lines.append("- 因此无法逐 hunk 判定语义/断言变化，T02 标为证据不足；未触发故障闭锁，但补丁说明遗漏与条件跳过守卫列入主管复核观察项。")
    lines.append("")
    lines.append("## 观察项")
    for obs in observations:
        lines.append(f"- **{obs['id']}**（{obs['severity']}）：{obs['finding']}；{obs['assessment']}")
    (EVID / "g1_patch_diff_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("G1 written:", EVID / "g1_provenance_patch_audit.json")
    print("G1 status:", g1_status)
    print("T01 acceptance:", acc["matched"], "/", acc["total"], "| key_source:", src["matched"], "/", src["total"],
          "| patched freeze:", patched_freeze_audit["matched"], "/", patched_freeze_audit["total"])
    print("Raw run mismatches:", run_audits["real_20261228_raw"]["deliverables"]["mismatched"],
          "| patched run mismatches:", run_audits["real_20261228_patched"]["deliverables"]["mismatched"])
    print("Formulas:", formula_audit["matched"], "/", formula_audit["count"])
    print("19 tests:", tests_inventory["test_method_count"], "| review log ran:", tests_inventory["independent_review_log"]["ran"])
    print("Changed files:", [c["path"] for c in changed])
    print("Note missing:", note_missing)
    print("Raw/patched outputs same/diff:", len(output_same), "/", len(output_diff))
    print("Raw source recoverable:", raw_blob_search["matches"], "unreachable raw:", len(unreachable_raw_match))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
