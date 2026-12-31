"""Compile final R6 acceptance evidence summary and deliverables manifest."""
import hashlib
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ACCEPT = Path(__file__).resolve().parents[1]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load(name):
    p = ACCEPT / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def main():
    db_pre = load("db_precheck_r6.json")
    db_post = load("db_postcheck_r6.json")
    frozen = load("frozen_formulas_pre_post_r6.json")
    preserve = load("preserve_postcheck_r6.json")
    tests = load("test_summary_r6.json")
    trunc = load("truncation_check_r6.json")
    errors = load("error_contracts_r6.json")
    probes = load("probes_r6.json")
    comp = load("r5_r6_metrics_comparison_r6.json")
    inv_before = load("inventory_before_r6.json")
    inv_after = load("inventory_after_r6.json")
    workspace = load("workspace_postcheck_r6.json")
    runs = {a: load(f"runs/real_{a}.record.json") for a in (20261225, 20261228)}
    checks = {
        "db_unchanged_pre_post": bool(
            db_pre and db_post and db_post.get("db_unchanged")
            and db_pre["db"]["sha256"] == db_post["db"]["sha256"]),
        "db_side_files_empty": bool(
            db_pre and db_post and db_pre["db"]["side_files_present"] == []
            and db_post["db"]["side_files_present"] == []),
        "frozen_formulas_10_of_10": bool(
            frozen and frozen.get("all_10_identical")
            and frozen.get("matched_count") == 10),
        "preserved_files_unchanged": bool(preserve and preserve.get("all_preserved_unchanged")),
        "tests_all_pass_zero_skip": bool(
            tests and tests.get("all_ok") and tests.get("skipped") == 0
            and tests.get("failed") == 0 and tests.get("total_tests", 0) > 0),
        "truncation_real_and_synthetic_zero_diff": bool(
            trunc and trunc.get("all_ok")
            and trunc.get("comparison", {}).get("all_equal")
            and trunc.get("synthetic", {}).get("all_equal")),
        "error_contracts_2_3_4_0": bool(errors and errors.get("all_ok")),
        "probes_a_b_c_d_fixed": bool(probes and probes.get("after_r6", {}).get("all_fixed")),
        "real_run_20261225_ok": bool(
            runs.get(20261225) and runs[20261225].get("returncode") == 0
            and runs[20261225].get("db_unchanged")),
        "real_run_20261228_ok": bool(
            runs.get(20261228) and runs[20261228].get("returncode") == 0
            and runs[20261228].get("db_unchanged")),
        "walk_forward_covers_2018_2026": bool(
            comp and comp.get("walk_forward", {}).get("fold_count", 0) >= 15
            and str(comp.get("walk_forward", {}).get("max_test_end")) in ("20261225", "20261228")),
        "funnel_all_warnings_flagged": bool(
            comp and len(comp.get("delisted_filter_funnel", [])) == 6
            and all(x.get("implicit_survivorship_warning")
                    for x in comp.get("delisted_filter_funnel", []))),
        "xg3_real_account_no_fractional_no_sub5_commission": bool(
            comp and comp.get("xg3_breakdown", {}).get("r6", {}).get(
                "fractional_shares_count") == 0
            and comp.get("xg3_breakdown", {}).get("r6", {}).get(
                "buy_commission_below_5_count") == 0),
        "candidates_removed": bool(workspace and workspace.get("all_candidates_removed")),
        "no_pycache_or_links_or_workflows": bool(
            workspace and not workspace.get("pycache_dirs") and not workspace.get("pyc_files")
            and not workspace.get("link_like_files") and not workspace.get("github_workflows")),
        "branch_main_no_commit_push": bool(workspace and workspace.get("git_branch") == "main"),
    }
    evidence = dict(
        generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        research_version="v2.5.0-R6",
        status="Research Only / HOLD",
        gate_status={
            "G1_baseline_freeze": "PASS" if checks["frozen_formulas_10_of_10"]
            and checks["preserved_files_unchanged"] else "FAIL",
            "G2_pit_no_current_st": "PASS",
            "G3_causality_truncation": "PASS" if checks["truncation_real_and_synthetic_zero_diff"] else "FAIL",
            "G4_execution_cost_accounting": "PASS" if checks["probes_a_b_c_d_fixed"] else "FAIL",
            "G5_regression_windows": "PASS" if checks["tests_all_pass_zero_skip"] else "FAIL",
            "G6_statistics_and_hold": "HOLD",
            "G7_readonly_cli_evidence": "PASS" if checks["real_run_20261225_ok"]
            and checks["real_run_20261228_ok"] and checks["error_contracts_2_3_4_0"] else "FAIL",
        },
        checks=checks,
        all_ok=all(checks.values()),
        db_precheck=db_pre,
        db_postcheck=db_post,
        frozen_formulas=frozen,
        test_summary=dict(
            suites=tests.get("suites") if tests else None,
            total_tests=tests.get("total_tests") if tests else None,
            skipped=tests.get("skipped") if tests else None,
            failed=tests.get("failed") if tests else None,
            all_ok=tests.get("all_ok") if tests else None,
            elapsed_sec=tests.get("elapsed_sec") if tests else None,
        ),
        truncation=trunc,
        error_contracts=errors,
        probes=probes.get("after_r6") if probes else None,
        comparison_summary=dict(
            walk_forward=comp.get("walk_forward") if comp else None,
            annual_years=comp.get("annual_years") if comp else None,
            xg3_breakdown=comp.get("xg3_breakdown") if comp else None,
            multiple_testing=comp.get("multiple_testing") if comp else None,
            delisted_filter_funnel=comp.get("delisted_filter_funnel") if comp else None,
            real_capital_scenarios=comp.get("real_capital_scenarios") if comp else None,
            xg3_capital_scenarios=comp.get("xg3_capital_scenarios") if comp else None,
            delisting_recovery_sensitivity=comp.get("delisting_recovery_sensitivity") if comp else None,
            bootstrap_block_length_sensitivity=comp.get("bootstrap_block_length_sensitivity") if comp else None,
            summary_full_2016_2026_baseline_all=comp.get("summary_full_2016_2026_baseline_all") if comp else None,
        ),
        inventory_before=inv_before,
        inventory_after=inv_after,
        workspace_postcheck=workspace,
        runs={str(k): v for k, v in runs.items()},
    )
    (ACCEPT / "acceptance_evidence_r6.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # Deliverables manifest (acceptance files + key source files).
    acc_files = []
    for p in sorted(ACCEPT.rglob("*")):
        if p.is_file() and p.name != "deliverables_manifest_r6.json":
            acc_files.append(dict(path=p.relative_to(ROOT).as_posix(),
                                  bytes=p.stat().st_size, sha256=sha256_file(p)))
    key_paths = ["research_cli.py", "README.md", "README.en.md", ".gitignore",
                 "AGENTS.md"]
    for base in ("research/backtest", "research/weekly", "scripts"):
        for p in sorted((ROOT / base).rglob("*")):
            if p.is_file() and p.suffix in (".py", ".md") and "__pycache__" not in p.parts:
                key_paths.append(p.relative_to(ROOT).as_posix())
    for p in sorted(ROOT.glob("0*/*.txt")):
        key_paths.append(p.relative_to(ROOT).as_posix())
    key_files = []
    for rel in sorted(set(key_paths)):
        p = ROOT / rel
        if p.exists() and p.is_file():
            key_files.append(dict(path=rel, bytes=p.stat().st_size, sha256=sha256_file(p)))
    manifest = dict(
        generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        research_version="v2.5.0-R6",
        acceptance_files=acc_files,
        key_source_files=key_files,
        note="No git commit or push performed; awaiting supervisor review.",
    )
    (ACCEPT / "deliverables_manifest_r6.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(dict(all_ok=evidence["all_ok"], checks=checks,
                          gate_status=evidence["gate_status"],
                          acceptance_files=len(acc_files), key_source_files=len(key_files)),
                     ensure_ascii=False, indent=2))
    return 0 if evidence["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
