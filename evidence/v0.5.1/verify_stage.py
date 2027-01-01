"""Local v0.5.1 acceptance runner; never executes historical evidence writers."""
import ast
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
ALLOWED = {
    "research_cli.py", "research/backtest/config.py",
    "research/backtest/runner.py", "research/backtest/walkforward.py",
    "research/backtest/diagnostics.py", "research/backtest/test_r1_cli.py",
    "research/backtest/test_r3_cli.py", "research/backtest/test_r6_fixes.py",
    "research/backtest/test_r5_fixes.py",
    "research/backtest/test_r1_causal_truncation.py", "README.md", "README.en.md",
    "research/backtest/README.md", "docs/通达信选股与指标-v0.5.1-开发任务书.md",
}


def snapshot(baseline):
    changed, missing, unchanged = [], [], 0
    for rel, info in baseline["files"].items():
        p = ROOT / rel
        if not p.is_file():
            missing.append(rel)
        elif hashlib.sha256(p.read_bytes()).hexdigest() != info["sha256"]:
            changed.append(rel)
        else:
            unchanged += 1
    db = ROOT / baseline["database_before"]["path"]
    stat = db.stat()
    db_same = (stat.st_size == baseline["database_before"]["bytes"]
               and stat.st_mtime_ns == baseline["database_before"]["mtime_ns"])
    all_files = [p for p in ROOT.rglob("*") if p.is_file()
                 and ".git" not in p.relative_to(ROOT).parts]
    return dict(unchanged_original_files=unchanged, changed=changed, missing=missing,
                out_of_scope_changes=sorted(set(changed) - ALLOWED),
                database_stat_unchanged=db_same, database_full_sha256="not_computed",
                files=len(all_files), logical_bytes=sum(p.stat().st_size for p in all_files),
                pycache_directories=[p.relative_to(ROOT).as_posix()
                                     for p in ROOT.rglob("__pycache__")])


def test_ids(suites):
    ids = []
    for folder, module in suites:
        tree = ast.parse((ROOT / folder / (module + ".py")).read_text(encoding="utf-8-sig"))
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                for method in node.body:
                    if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)) and method.name.startswith("test_"):
                        ids.append(f"{folder}/{module}/{node.name}.{method.name}")
    return ids


def original_test_changes(suites, original_ids):
    changed = []
    required = set(original_ids)
    for folder, module in suites:
        rel = f"{folder}/{module}.py"
        old = subprocess.check_output(["git", "show", f"HEAD:{rel}"], cwd=ROOT).decode("utf-8-sig")
        current = (ROOT / rel).read_text(encoding="utf-8-sig")
        def methods(text):
            return {f"{folder}/{module}/{cls.name}.{method.name}": ast.dump(method)
                    for cls in ast.parse(text).body if isinstance(cls, ast.ClassDef)
                    for method in cls.body if isinstance(method, ast.FunctionDef)
                    and method.name.startswith("test_")}
        before, after = methods(old), methods(current)
        changed.extend(identity for identity in before if identity in required
                       and before[identity] != after.get(identity))
    return sorted(changed)


def approved_version_test_changes(changed_tests):
    """Allow only the two version literals explicitly approved on 2027-01-01."""
    rel = "research/backtest/test_r5_fixes.py"
    identity = ("research/backtest/test_r5_fixes/"
                "R5StrategyAndDescriptionTests.test_p2_4_governance_description_consistency")
    if identity not in changed_tests:
        return []
    old = subprocess.check_output(["git", "show", f"HEAD:{rel}"], cwd=ROOT).decode("utf-8-sig")
    expected = old.replace("\r\n", "\n")
    for variable in ("cfg", "c2"):
        assertion = f'self.assertEqual({variable}["research_version"], "v2.5.0-R6")'
        if expected.count(assertion) != 1:
            return []
        expected = expected.replace(assertion, assertion.replace("v2.5.0-R6", "v0.5.1"))
    if (ROOT / rel).read_text(encoding="utf-8-sig") != expected:
        return []
    return [dict(identity=identity, literal_updates=2, before="v2.5.0-R6",
                 after="v0.5.1", authorization="user confirmation on 2027-01-01",
                 all_other_file_content_unchanged=True)]


def document_checks():
    errors = []
    content = {}
    for rel in ("README.md", "README.en.md", "research/backtest/README.md"):
        p = ROOT / rel
        text = p.read_text(encoding="utf-8")
        content[rel] = text
        lines = text.splitlines()
        if sum(line.startswith("# ") for line in lines) != 1:
            errors.append(f"{rel}: expected one H1")
        if sum(line.lstrip().startswith("```") for line in lines) % 2:
            errors.append(f"{rel}: unbalanced code fences")
        if "v0.5.1" not in text:
            errors.append(f"{rel}: missing current version")
        for target in re.findall(r"\[[^\]]*\]\(([^)]+)\)", text):
            if "://" not in target and not target.startswith("#"):
                if not (p.parent / target.split("#")[0]).exists():
                    errors.append(f"{rel}: missing link {target}")
    table = lambda text: [line for line in text.splitlines() if line.startswith("| XG")]
    if table(content["README.md"]) != table(content["README.en.md"]):
        errors.append("bilingual numerical tables differ")
    dependencies = {}
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            name, expected = line.split("==")
            actual = importlib.metadata.version(name)
            dependencies[name] = actual
            if actual != expected:
                errors.append(f"dependency mismatch: {name}")
    return dict(errors=errors, core_dependencies=dependencies,
                numerical_table_rows=len(table(content["README.md"])),
                visual_browser_render="not_run; Markdown structure and local targets checked")


def main():
    label = sys.argv[1]
    if not re.fullmatch(r"[a-z0-9_]+", label):
        raise ValueError("invalid evidence label")
    target = OUT / (label + "_results.json")
    log_path = OUT / (label + "_tests.txt")
    if target.exists() or log_path.exists():
        raise FileExistsError("refusing to overwrite stage evidence")
    baseline = json.loads((OUT / "baseline_inventory.json").read_text(encoding="utf-8"))
    suites = baseline["suites"]
    current_ids = test_ids(suites)
    missing_ids = sorted(set(baseline["original_test_ids"]) - set(current_ids))
    changed_tests = original_test_changes(suites, baseline["original_test_ids"])
    approved_changes = approved_version_test_changes(changed_tests)
    unapproved_changes = sorted(set(changed_tests) - {row["identity"] for row in approved_changes})
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    results = []
    with log_path.open("x", encoding="utf-8", newline="\n") as log:
        for folder, module in suites:
            started = time.monotonic()
            try:
                proc = subprocess.run([sys.executable, "-B", "-m", "unittest", "-v", module],
                    cwd=ROOT / folder, env=env, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=100)
                text = proc.stdout + proc.stderr
                code = proc.returncode
            except subprocess.TimeoutExpired as exc:
                text = str(exc)
                code = -1
            # Retain complete test output without publishing local account/temp paths.
            text = text.replace(str(ROOT), "<repo>").replace(ROOT.as_posix(), "<repo>")
            text = text.replace(str(Path.home()), "<home>")
            match = re.search(r"Ran (\d+) tests?", text)
            skipped = bool(re.search(r"\.\.\. skipped|OK \(skipped=", text))
            entry = dict(folder=folder, module=module, exit_code=code,
                         tests=int(match.group(1)) if match else 0, skipped=skipped,
                         elapsed_sec=round(time.monotonic() - started, 3))
            entry["passed"] = code == 0 and entry["tests"] > 0 and not skipped
            results.append(entry)
            log.write(f"\n=== {folder}/{module} ===\n{text}\n")
            log.flush()
            print(json.dumps(entry), flush=True)
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", "*.py"], cwd=ROOT).decode("utf-8").split("\0")
    syntax_errors = []
    for rel in filter(None, tracked):
        try:
            ast.parse((ROOT / rel).read_text(encoding="utf-8-sig"), filename=rel)
        except SyntaxError as exc:
            syntax_errors.append(dict(path=rel, error=str(exc)))
    preservation = snapshot(baseline)
    documents = document_checks()
    evidence_scripts = sorted(OUT.glob("*.py"))
    for p in evidence_scripts:
        ast.parse(p.read_text(encoding="utf-8"), filename=p.name)
    passed = (all(r["passed"] for r in results) and not missing_ids and not unapproved_changes and not syntax_errors
              and not documents["errors"]
              and not preservation["missing"] and not preservation["out_of_scope_changes"]
              and preservation["database_stat_unchanged"])
    report = dict(label=label, passed=passed, suites=results,
                  tests=sum(r["tests"] for r in results), original_test_count=len(baseline["original_test_ids"]),
                  current_test_identity_count=len(current_ids), missing_original_test_ids=missing_ids,
                  modified_original_test_methods=changed_tests,
                  approved_original_test_changes=approved_changes,
                  unapproved_original_test_changes=unapproved_changes,
                  syntax_checked=sum(bool(p) for p in tracked), syntax_errors=syntax_errors,
                  additional_evidence_scripts_parsed=[p.name for p in evidence_scripts],
                  documents=documents, preservation=preservation)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "suites"}, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
