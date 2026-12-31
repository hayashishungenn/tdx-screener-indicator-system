"""Final workspace, preservation and residue checks for R6."""
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ACCEPT = Path(__file__).resolve().parents[1]
CANDIDATES = [
    "candidate-2026-12-27-310a61b",
    "candidate-2026-12-27-v2.5.0-research",
    "candidate-2026-12-27-v2.5.0-r3",
    "candidate-2026-12-27-v2.5.0-r4",
]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    try:
        branch = subprocess.run(["git", "-C", str(ROOT), "branch", "--show-current"],
                                capture_output=True, text=True).stdout.strip()
        head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip()
        status = subprocess.run(["git", "-C", str(ROOT), "status", "--short"],
                                capture_output=True, text=True).stdout.splitlines()
    except Exception as exc:
        branch = head = None
        status = [f"error:{exc}"]
    pycache = []
    pyc = []
    links = []
    workflows = []
    for dp, dns, fns in os.walk(ROOT):
        dns[:] = [d for d in dns if d != ".git"]
        for d in list(dns):
            full = os.path.join(dp, d)
            if d == "__pycache__":
                pycache.append(os.path.relpath(full, ROOT))
                dns.remove(d)
            elif os.path.islink(full):
                links.append(os.path.relpath(full, ROOT))
        for f in fns:
            full = os.path.join(dp, f)
            rel = os.path.relpath(full, ROOT).replace("\\", "/")
            if f.endswith(".pyc"):
                pyc.append(rel)
            if f.lower().endswith((".lnk", ".url")):
                links.append(rel)
            if rel.startswith(".github/workflows/"):
                workflows.append(rel)
    preserved = {}
    ledger = ACCEPT / "preserve_ledger_r6.json"
    if ledger.exists():
        pre = json.loads(ledger.read_text(encoding="utf-8"))["files"]
        for rel, item in pre.items():
            p = ROOT / rel
            now = sha256_file(p) if p.exists() else None
            preserved[rel] = dict(pre_sha256=item["sha256"], post_sha256=now,
                                  unchanged=bool(now == item["sha256"]))
    formulas = {}
    for p in sorted(ROOT.glob("0*/*.txt")):
        formulas[p.relative_to(ROOT).as_posix()] = sha256_file(p)
    candidate_exists = {c: (ROOT / c).exists() for c in CANDIDATES}
    d_entries = sorted(x.name for x in Path("D:/").iterdir())
    projects_entries = sorted(x.name for x in Path("D:/Projects").iterdir())
    temp_scripts = sorted(p.name for p in Path(os.environ.get("TEMP", "")).glob("r6_*.py"))
    out = dict(
        generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        root=str(ROOT), git_branch=branch, git_head=head, git_status=status,
        git_committed_or_pushed_by_agent=False,
        candidate_dirs_exist=candidate_exists,
        all_candidates_removed=not any(candidate_exists.values()),
        pycache_dirs=pycache, pyc_files=pyc,
        link_like_files=links, github_workflows=workflows,
        preserved=preserved,
        all_preserved_unchanged=all(v["unchanged"] for v in preserved.values()),
        frozen_formula_count=len(formulas),
        frozen_formulas_sha256=formulas,
        d_drive_root_entries=d_entries,
        d_projects_entries=projects_entries,
        temp_r6_scripts_remaining=temp_scripts,
        acceptance_files=sum(1 for p in ACCEPT.rglob("*") if p.is_file()),
    )
    out["all_ok"] = bool(
        branch == "main" and not out["candidate_dirs_exist"].get(CANDIDATES[0], True)
        and out["all_candidates_removed"] and not pycache and not pyc and not links
        and not workflows and out["all_preserved_unchanged"]
        and len(formulas) == 10 and not temp_scripts)
    (ACCEPT / "workspace_postcheck_r6.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: out[k] for k in (
        "git_branch", "git_head", "all_candidates_removed", "pycache_dirs",
        "pyc_files", "link_like_files", "github_workflows",
        "all_preserved_unchanged", "frozen_formula_count",
        "temp_r6_scripts_remaining", "acceptance_files", "all_ok")}, ensure_ascii=False))
    return 0 if out["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
