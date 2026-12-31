"""R7 G0: environment snapshot, read-only DB check, protected baseline and static no-network scan."""
import locale
import os
import platform
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r7_common import (DB_PATH, EVID, R6, ROOT, TASK_BOOK, now, read_json,
                       resource_snapshot, run_cmd, sha256_file, write_json)

EXPECTED_TASK_SHA = "1FE1282FF24D202791BBEE1A8195FF1CF9F9A0DAC63D43D8CAC7C0184AF36F02"
# Built by concatenation so the scanner source itself does not contain the
# literal patterns it searches for (self-match avoidance).
NETWORK_PATTERNS = [
    r"\bimport\s+" + "socket" + r"\b",
    r"\bimport\s+" + "requests" + r"\b",
    r"\bfrom\s+" + "requests" + r"\b",
    r"\bimport\s+" + "urllib" + r"\b",
    r"\bfrom\s+" + "urllib" + r"\b",
    r"\bimport\s+" + "http" + r"\.client\b",
    r"\bimport\s+" + "httpx" + r"\b",
    r"\bimport\s+" + "aiohttp" + r"\b",
    r"\bimport\s+" + "ftplib" + r"\b",
    r"\bimport\s+" + "smtplib" + r"\b",
    r"\bimport\s+" + "paramiko" + r"\b",
    r"\bimport\s+" + "websocket" + r"\b",
    r"\bfrom\s+" + "websocket" + r"\b",
    r"\bimport\s+" + "telnetlib" + r"\b",
    r"Invoke-" + "WebRequest",
    r"urllib" + r"\.request",
]
TRADE_DEPLOY_PATTERNS = [
    "实盘" + "下单", "下单" + "接口", "券商" + "接口",
    "broker" + "_api", "place" + "_order", "submit" + "_order",
    "实盘" + "交易", "生产" + "部署", "deploy" + "_prod",
]


def scan_patterns(paths):
    hits = []
    net_re = [re.compile(p, re.I) for p in NETWORK_PATTERNS]
    trade_re = [re.compile(p, re.I) for p in TRADE_DEPLOY_PATTERNS]
    for path in paths:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception as exc:
            hits.append(dict(path=str(path), error=repr(exc)))
            continue
        for lineno, line in enumerate(lines, 1):
            for rx in net_re:
                if rx.search(line):
                    hits.append(dict(path=str(path), line=lineno, kind="network",
                                     pattern=rx.pattern, text=line.strip()[:200]))
            for rx in trade_re:
                if rx.search(line):
                    hits.append(dict(path=str(path), line=lineno, kind="trade_or_deploy",
                                     pattern=rx.pattern, text=line.strip()[:200]))
    return hits


def main():
    out = dict(
        generated_at=now(),
        research_version="v2.5.0-R7",
        status="Research Only / HOLD",
        task_book=dict(
            path=str(TASK_BOOK),
            exists=TASK_BOOK.exists(),
            bytes=TASK_BOOK.stat().st_size if TASK_BOOK.exists() else None,
            sha256=sha256_file(TASK_BOOK) if TASK_BOOK.exists() else None,
            expected_sha256=EXPECTED_TASK_SHA,
            sha256_case_insensitive_match=(
                TASK_BOOK.exists()
                and sha256_file(TASK_BOOK).upper() == EXPECTED_TASK_SHA),
        ),
        runtime=dict(
            python_executable=sys.executable,
            python_version=sys.version,
            platform=platform.platform(),
            system=platform.system(),
            release=platform.release(),
            machine=platform.machine(),
            preferred_encoding=locale.getpreferredencoding(False),
            filesystem_encoding=sys.getfilesystemencoding(),
            stdout_encoding=getattr(sys.stdout, "encoding", None),
            env=dict(
                PYTHONIOENCODING=os.environ.get("PYTHONIOENCODING"),
                PYTHONUTF8=os.environ.get("PYTHONUTF8"),
                PYTHONDONTWRITEBYTECODE=os.environ.get("PYTHONDONTWRITEBYTECODE"),
                VIRTUAL_ENV=os.environ.get("VIRTUAL_ENV"),
            ),
        ),
        workspace=dict(
            cwd=os.getcwd(),
            repo_root=str(ROOT),
            evidence_dir=str(EVID),
            evidence_dir_inside_repo=str(EVID).lower().startswith(str(ROOT).lower()),
            evidence_dir_overlaps_r6=str(EVID).lower().startswith(str(R6).lower()),
        ),
    )

    # --- git / single-workspace state (read-only) ---
    git_info = {}
    for key, args in {
        "branch": ["git", "-C", str(ROOT), "branch", "--show-current"],
        "head": ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
        "status_short": ["git", "-C", str(ROOT), "status", "--short"],
        "remotes": ["git", "-C", str(ROOT), "remote", "-v"],
        "worktrees": ["git", "-C", str(ROOT), "worktree", "list", "--porcelain"],
    }.items():
        res = run_cmd(args, cwd=ROOT)
        git_info[key] = dict(returncode=res["returncode"], stdout=res["stdout"].strip(),
                             stderr=res["stderr"].strip())
    out["git"] = git_info

    workflows = sorted(str(p.relative_to(ROOT)).replace("\\", "/")
                       for p in (ROOT / ".github" / "workflows").glob("*")) \
        if (ROOT / ".github" / "workflows").exists() else []
    pycache_dirs = sorted(str(p.relative_to(ROOT)).replace("\\", "/")
                          for p in ROOT.rglob("__pycache__") if ".git" not in p.parts)
    pyc_files = sorted(str(p.relative_to(ROOT)).replace("\\", "/")
                       for p in ROOT.rglob("*.pyc") if ".git" not in p.parts)
    repo_files = []
    for base, dirs, files in os.walk(ROOT):
        if ".git" in Path(base).parts:
            dirs[:] = []
            continue
        for f in files:
            repo_files.append(str((Path(base) / f).relative_to(ROOT)).replace("\\", "/"))
    out["repo_hygiene"] = dict(
        github_workflows=workflows,
        pycache_dirs=pycache_dirs,
        pyc_files=pyc_files,
        repo_file_count_excluding_git=len(repo_files),
        evidence_files_preexisting=sorted(
            str(p.relative_to(EVID)).replace("\\", "/")
            for p in EVID.rglob("*") if p.is_file()) if EVID.exists() else [],
    )

    # --- DB metadata and read-only verification ---
    db = dict(
        path=str(DB_PATH),
        exists=DB_PATH.exists(),
        is_file=DB_PATH.is_file(),
    )
    if DB_PATH.exists():
        st0 = DB_PATH.stat()
        side_candidates = [str(DB_PATH) + suf for suf in ("-wal", "-shm", "-journal")]
        db.update(
            bytes=st0.st_size,
            mtime_epoch=st0.st_mtime,
            mtime_local=now(),
            side_files_present=[s for s in side_candidates if Path(s).exists()],
        )
        # R6 precheck reference
        r6_pre = read_json(R6 / "db_precheck_r6.json")["db"]
        db["r6_precheck"] = dict(bytes=r6_pre.get("bytes"),
                                 mtime_epoch=r6_pre.get("mtime_epoch"),
                                 sha256=r6_pre.get("sha256"))
        db["matches_r6_size_and_mtime"] = (
            db["bytes"] == r6_pre.get("bytes")
            and abs(float(db["mtime_epoch"]) - float(r6_pre.get("mtime_epoch"))) < 1e-6)
        con = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            con.execute("PRAGMA query_only=ON")
            db["query_only_flag"] = int(con.execute("PRAGMA query_only").fetchone()[0])
            tables = [r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            schema = {}
            counts = {}
            for t in tables:
                cols = [dict(cid=r[0], name=r[1], type=r[2], notnull=r[3], pk=r[5])
                        for r in con.execute(f"PRAGMA table_info({t})")]
                schema[t] = cols
                counts[t] = int(con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
            indexes = [dict(name=r[0], table=r[1], sql=r[2]) for r in con.execute(
                "SELECT name, tbl_name, sql FROM sqlite_master WHERE type='index' ORDER BY name")]
            db["tables"] = tables
            db["table_row_counts"] = counts
            db["schema"] = schema
            db["indexes"] = indexes
            write_attempt = dict(attempted="CREATE TABLE r7_readonly_probe (x INTEGER)", blocked=False)
            try:
                con.execute("CREATE TABLE r7_readonly_probe (x INTEGER)")
                write_attempt["blocked"] = False
            except sqlite3.OperationalError as exc:
                write_attempt["blocked"] = True
                write_attempt["error"] = str(exc)
            db["write_attempt"] = write_attempt
        finally:
            con.close()
        st1 = DB_PATH.stat()
        db["stat_after"] = dict(bytes=st1.st_size, mtime_epoch=st1.st_mtime,
                                unchanged=(st1.st_size == st0.st_size
                                           and abs(st1.st_mtime - st0.st_mtime) < 1e-6))
        db["side_files_after"] = [s for s in side_candidates if Path(s).exists()]
        db["sha256_before"] = sha256_file(DB_PATH)
        db["sha256_matches_r6_precheck"] = (
            db["sha256_before"].lower() == str(r6_pre.get("sha256", "")).lower())
    out["database"] = db

    # --- protected baseline: R6 evidence + source + formulas + task books ---
    protected = {}
    for p in sorted(R6.rglob("*")):
        if p.is_file():
            rel = p.relative_to(ROOT).as_posix()
            protected[rel] = p
    deliverables = read_json(R6 / "deliverables_manifest_r6.json")
    for item in deliverables.get("key_source_files", []):
        p = ROOT / item["path"]
        if p.exists():
            protected[p.relative_to(ROOT).as_posix()] = p
    for rel in (
        "AGENTS.md",
        "README.md", "README.en.md", ".gitignore",
        "docs/通达信选股与指标-v2.5.0-R7-开发任务书.md",
        "docs/2026-12-28-v2.5.0-R5-Helium-Medium-研究与开发任务书.md",
        "docs/2026-12-28-v2.5.0-R5-review-and-R6-plan/tdx-screener-indicator-system-v2.5.0-R6-开发任务书.md",
        "research/weekly/2026-12-24-TDX-Helium-P0-时点复权与公式引擎整改任务书.md",
        "research/weekly/2026-12-24-主板选股回测真实性与周池任务书.md",
    ):
        p = ROOT / rel
        if p.exists():
            protected[p.relative_to(ROOT).as_posix()] = p
    snapshot = {}
    for rel, p in sorted(protected.items()):
        st = p.stat()
        snapshot[rel] = dict(bytes=st.st_size, mtime_epoch=st.st_mtime,
                             sha256=sha256_file(p))
    formulas_expected = {f["path"]: f["sha256"] for f in read_json(R6 / "freeze_manifest_r6.json")["files"]
                         if f["path"].lower().endswith(".txt") and f["path"].split("/")[0][:2] in ("01", "02", "03")}
    formula_check = {}
    for rel, exp in sorted(formulas_expected.items()):
        p = ROOT / rel
        actual = snapshot.get(rel, {}).get("sha256")
        formula_check[rel] = dict(expected=exp, actual=actual, match=actual == exp)
    protected_out = dict(
        generated_at=now(),
        scope="R6 acceptance tree + R6 key source manifests + 10 frozen formulas + task books/AGENTS",
        file_count=len(snapshot),
        files=snapshot,
        formulas_count=len(formula_check),
        formulas_all_match=bool(formula_check) and all(v["match"] for v in formula_check.values()),
        formula_check=formula_check,
        db_precheck_reference=out["database"].get("r6_precheck"),
    )
    write_json(EVID / "g0_protected_baseline.json", protected_out)

    # --- static no-network / no-trade-deploy scan ---
    scan_roots = [ROOT / "research_cli.py",
                  ROOT / "research" / "backtest",
                  ROOT / "research" / "weekly",
                  EVID / "scripts"]
    scan_files = []
    for r in scan_roots:
        if r.is_file():
            scan_files.append(r)
        elif r.is_dir():
            scan_files.extend(sorted(p for p in r.rglob("*.py") if "__pycache__" not in p.parts))
    hits = scan_patterns(scan_files)
    out["static_scan"] = dict(
        scanned_python_files=len(scan_files),
        roots=[str(r.relative_to(ROOT)).replace("\\", "/") for r in scan_roots],
        hits=hits,
        network_hits=[h for h in hits if h.get("kind") == "network"],
        trade_or_deploy_hits=[h for h in hits if h.get("kind") == "trade_or_deploy"],
        limitation="static source scan only; OS-level egress monitoring not performed",
    )

    # --- resource check before any heavy replay ---
    res = resource_snapshot()
    write_json(EVID / "g0_resource_check.json", res)
    out["resource_check"] = res

    # --- gate summary ---
    g0_ok = bool(
        out["workspace"]["evidence_dir_inside_repo"]
        and not out["workspace"]["evidence_dir_overlaps_r6"]
        and db.get("exists")
        and db.get("query_only_flag") == 1
        and db.get("write_attempt", {}).get("blocked")
        and db.get("stat_after", {}).get("unchanged")
        and db.get("sha256_matches_r6_precheck")
        and protected_out["formulas_all_match"]
        and not out["repo_hygiene"]["github_workflows"]
    )
    out["gate"] = dict(
        gate_id="G0",
        status="PASS" if g0_ok else "FAIL_CLOSED",
        checks=dict(
            single_original_project_dir=out["workspace"]["evidence_dir_inside_repo"],
            no_new_repo_or_worktree=(
                git_info.get("branch", {}).get("stdout") == "main"
                and git_info.get("worktrees", {}).get("stdout", "").count("worktree ") <= 1),
            db_readonly_open=db.get("query_only_flag") == 1,
            db_write_blocked=bool(db.get("write_attempt", {}).get("blocked")),
            db_unchanged_stat=bool(db.get("stat_after", {}).get("unchanged")),
            db_matches_r6_sha256=bool(db.get("sha256_matches_r6_precheck")),
            frozen_formulas_unchanged=protected_out["formulas_all_match"],
            evidence_dir_separate=not out["workspace"]["evidence_dir_overlaps_r6"],
            no_github_workflows=not out["repo_hygiene"]["github_workflows"],
            no_network_imports_in_scan=not out["static_scan"]["network_hits"],
            heavy_replay_resource_gate_pass=res["heavy_gate_pass"],
        ),
        heavy_replay_resource_gate=dict(
            passed=res["heavy_gate_pass"], reason=res["heavy_gate_reason"],
            available_gib=res["available_gib"], threshold_gib=res["threshold_gib"],
            other_heavy_backtests=res["other_heavy_backtests"],
            action="暂停重任务并保留阶段证据" if not res["heavy_gate_pass"] else "允许进入重任务",
        ),
    )
    out["all_checks_pass_except_resource_gate"] = all(
        v for k, v in out["gate"]["checks"].items() if k != "heavy_replay_resource_gate_pass")
    write_json(EVID / "g0_environment.json", out)

    print("G0 written:", EVID / "g0_environment.json")
    print("G0 gate:", out["gate"]["status"])
    print("DB query_only:", db.get("query_only_flag"), "write blocked:", db.get("write_attempt", {}).get("blocked"))
    print("DB sha256 match R6:", db.get("sha256_matches_r6_precheck"))
    print("Protected files:", len(snapshot), "formulas:", len(formula_check), "all match:", protected_out["formulas_all_match"])
    print("Static network hits:", len(out["static_scan"]["network_hits"]),
          "trade/deploy hits:", len(out["static_scan"]["trade_or_deploy_hits"]))
    print("Resource:", res["available_gib"], "GiB; other heavy:", len(res["other_heavy_backtests"]),
          "; gate pass:", res["heavy_gate_pass"], ";", res["heavy_gate_reason"])
    print("Tables:", db.get("tables"))
    print("Row counts:", db.get("table_row_counts"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
