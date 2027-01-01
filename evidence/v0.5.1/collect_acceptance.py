"""Collect synthetic correctness cases and environment facts for v0.5.1."""
import hashlib
import importlib.metadata
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / "research/backtest")]


def main():
    from test_r6_fixes import AnnualCacheIsolationTests, RecoveryPropagationTests
    from research.backtest.config import portfolio_settings
    from research.backtest.runner import evaluate_all
    from research.backtest.walkforward import annual_performance, simulate_with_boundary_purge
    from research.backtest.portfolio import run_portfolio
    from research_cli import verify_frozen_formulas

    target = OUT / "regression_cases.json"
    if target.exists():
        raise FileExistsError("refusing to overwrite case evidence")
    recovery_cases = []
    for rate, expected in ((1.0, -20.0), (0.5, -60.0), (0.0, -100.0)):
        helper = RecoveryPropagationTests()
        scan, cfg = helper.case(rate)
        cost = cfg["cost_scenarios"]["baseline"]
        params = portfolio_settings(cfg)
        direct, nav = run_portfolio(scan["signals"], scan["stock_map"], scan["calendar"],
            cfg["start_date"], cfg["asof"], cost, capacity=1, holding_days=3,
            delisting_recovery_rate=rate, **params)
        wrapped = simulate_with_boundary_purge(scan["signals"], scan["stock_map"],
            scan["calendar"], cfg["start_date"], cfg["asof"], cost,
            3, 1, params, False, delisting_recovery_rate=rate)
        cleaned = [{k: v for k, v in t.items() if k != "actual_exit_horizon"}
                   for t in wrapped["trades"]]
        value = wrapped["trades"][0]["net_return_pct"]
        recovery_cases.append(dict(configured_rate=rate, actual_rate=wrapped["trades"][0]["delisting_recovery_rate"],
            expected_return_pct=expected, actual_return_pct=value,
            exit_date=wrapped["trades"][0]["exit_date"], final_cash=wrapped["nav"][-1]["cash"],
            complete_trades_equal=cleaned == direct, complete_nav_equal=wrapped["nav"] == nav,
            passed=abs(value - expected) < 1e-8 and cleaned == direct and wrapped["nav"] == nav))
    annual_cases = []
    for name in ("baseline", "high"):
        for capacity in (1, 2):
            scan, cfg = AnnualCacheIsolationTests().case()
            cfg["walk_forward"].update(cost_scenario=name, capacity=capacity)
            cfg["default_capacity"] = capacity
            cost = cfg["cost_scenarios"][name]
            cfg["cost_scenarios"] = {name: cost}
            evaluate_all(scan, cfg, progress=False)
            cached = annual_performance(scan, cfg)
            fresh_scan = dict(scan)
            fresh_scan.pop("_annual_cache", None)
            fresh = annual_performance(fresh_scan, cfg)
            trades, nav = run_portfolio(scan["signals"], scan["stock_map"], scan["calendar"],
                cfg["start_date"], cfg["asof"], cost, capacity=capacity, holding_days=2,
                delisting_recovery_rate=1.0, **portfolio_settings(cfg))
            entry = scan["_annual_cache"]["XG1_main"]
            cleaned = [{k: v for k, v in t.items() if k != "actual_exit_horizon"}
                       for t in entry["trades"]]
            annual_cases.append(dict(cost_scenario=name, capacity=capacity, cost=cost,
                cached_return_pct=cached[0]["nav_year_return_pct"],
                independent_return_pct=fresh[0]["nav_year_return_pct"],
                complete_trades_equal=cleaned == trades, complete_nav_equal=entry["nav"] == nav,
                passed=cached == fresh and cleaned == trades and entry["nav"] == nav))
    help_run = subprocess.run([sys.executable, "-B", str(ROOT / "research_cli.py"), "--help"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=20)
    versions = {name: importlib.metadata.version(name) for name in ("numpy", "pandas")}
    formula = verify_frozen_formulas({})
    result = dict(version="v0.5.1", python=sys.version.split()[0], core_dependencies=versions,
                  core_imports="executed by this collector and full regression", clean_machine_install="not_run",
                  formula_count=formula["count"], cli_help_exit=help_run.returncode,
                  cli_help_declares_current_version="v0.5.1" in help_run.stdout,
                  recovery_cases=recovery_cases, annual_cases=annual_cases,
                  full_market_backtest="not_run", client_formula_compilation="not_run")
    result["passed"] = (all(row["passed"] for row in recovery_cases + annual_cases)
                        and formula["count"] == 10 and help_run.returncode == 0
                        and result["cli_help_declares_current_version"])
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


def write_manifest():
    from research.backtest.config import FROZEN_FORMULA_HASHES
    from research_cli import check_freeze_manifest
    target = OUT / "source_manifest_accepted.json"
    if target.exists():
        raise FileExistsError("refusing to overwrite source manifest")
    acceptance = json.loads((OUT / "acceptance_results.json").read_text(encoding="utf-8"))
    if not acceptance["passed"]:
        raise ValueError("full acceptance must pass before producing the accepted source manifest")
    paths = {
        "README.md", "README.en.md", "requirements.txt", "research_cli.py",
        "research/backtest/README.md", "research/backtest/config.py",
        "research/backtest/runner.py", "research/backtest/walkforward.py",
        "research/backtest/diagnostics.py", "research/backtest/test_r1_cli.py",
        "research/backtest/test_r3_cli.py", "research/backtest/test_r6_fixes.py",
        "research/backtest/test_r5_fixes.py",
        "docs/通达信选股与指标-v0.5.1-开发任务书.md",
        "docs/通达信选股与指标-v0.5.1-开发验收报告.md",
        "docs/通达信选股与指标-v0.5.1-仓库瘦身核查报告.md",
        *FROZEN_FORMULA_HASHES,
    }
    paths.update(p.relative_to(ROOT).as_posix() for p in OUT.iterdir()
                 if p.is_file() and p.name not in (target.name, "delivery_inventory_accepted.json"))
    baseline = json.loads((OUT / "baseline_inventory.json").read_text(encoding="utf-8"))
    result = dict(version="v0.5.1", scope="complete_baseline", base=".",
                  acceptance_evidence="evidence/v0.5.1/acceptance_results.json",
                  acceptance_passed=acceptance["passed"],
                  baseline_commit=baseline["head"],
                  identity="current working-tree bytes; acceptance status is recorded separately; final commit is reported separately",
                  exclusions=["this source_manifest_accepted.json", "delivery_inventory_accepted.json (final size receipt)",
                              ".git", "unchanged historical files already inventoried in baseline_inventory.json"],
                  files={rel: hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() for rel in sorted(paths)})
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    checked = check_freeze_manifest(target)
    print(json.dumps(dict(source_manifest_entries=checked["count"], scope=checked["scope"], verified=True)))
    return 0


def write_inventory():
    from verify_stage import snapshot
    target = OUT / "delivery_inventory_accepted.json"
    if target.exists():
        raise FileExistsError("refusing to overwrite final inventory")
    baseline = json.loads((OUT / "baseline_inventory.json").read_text(encoding="utf-8"))
    preservation = snapshot(baseline)
    files = [p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.relative_to(ROOT).parts]
    base_bytes = sum(p.stat().st_size for p in files)
    tree = {}
    for p in files:
        rel = p.relative_to(ROOT)
        key = rel.parts[0] if len(rel.parts) > 1 else "<root files>"
        item = tree.setdefault(key, dict(files=0, logical_bytes=0))
        item["files"] += 1
        item["logical_bytes"] += p.stat().st_size
    evidence_bytes = tree["evidence"]["logical_bytes"]
    tree["evidence"]["files"] += 1
    result = dict(version="v0.5.1", root=".", branch=subprocess.check_output(
        ["git", "branch", "--show-current"], cwd=ROOT, text=True).strip(),
        baseline_files=baseline["files_count"], baseline_logical_bytes=baseline["logical_bytes"],
        files=len(files) + 1, logical_bytes=0, tree=tree,
        unchanged_original_files=preservation["unchanged_original_files"],
        changed_original_files=preservation["changed"], missing_original_files=preservation["missing"],
        out_of_scope_changes=preservation["out_of_scope_changes"],
        database_stat_unchanged=preservation["database_stat_unchanged"], database_full_sha256="not_computed",
        pycache_directories=preservation["pycache_directories"],
        deleted_repository_files=0, released_repository_bytes=0,
        new_paths=sorted(p.relative_to(ROOT).as_posix() for p in files
                         if p.relative_to(ROOT).as_posix() not in baseline["files"]) + [target.relative_to(ROOT).as_posix()],
        background_services_started=0, installable_artifact="not_applicable: Python source CLI",
        metric="logical bytes including this receipt, excluding .git; no disk-cluster claims")
    while True:
        encoded = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        size = len(encoded)
        if result["logical_bytes"] == base_bytes + size and tree["evidence"]["logical_bytes"] == evidence_bytes + size:
            break
        result["logical_bytes"] = base_bytes + size
        tree["evidence"]["logical_bytes"] = evidence_bytes + size
    target.write_bytes(encoded)
    final = [p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.relative_to(ROOT).parts]
    assert len(final) == result["files"]
    assert sum(p.stat().st_size for p in final) == result["logical_bytes"]
    assert not result["missing_original_files"] and not result["out_of_scope_changes"]
    assert result["database_stat_unchanged"]
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["manifest"]:
        raise SystemExit(write_manifest())
    if sys.argv[1:] == ["inventory"]:
        raise SystemExit(write_inventory())
    raise SystemExit(main())
