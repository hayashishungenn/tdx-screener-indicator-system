"""Verify R6 CLI exit-code contracts (2/3/4/0) and read-only SQLite guard."""
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ACCEPT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "research" / "backtest"))
sys.path.insert(0, str(ROOT))
from test_r1_cli import build_db, make_config  # noqa: E402
from research.backtest.data import connect_ro  # noqa: E402

CLI = ROOT / "research_cli.py"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(args):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, "-B", str(CLI)] + [str(a) for a in args],
                          cwd=str(ROOT), env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def main():
    work = ACCEPT / "runs" / "_tmp_error_contracts"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)
    out = {}
    try:
        asof = 20261231
        db = work / "s.db"
        build_db(db, asof, 20261229)
        pre = sha(db)
        # 1) invalid window -> exit 2
        cfg = make_config(asof)
        cfg["windows"] = {"bad": [20261231, 20260101]}
        cp = work / "bad.json"
        cp.write_text(json.dumps(cfg), encoding="utf-8")
        o = work / "out_bad"
        r = run(["--db", db, "--asof", asof, "--config", cp, "--out", o, "--skip-xg3"])
        out["invalid_window"] = dict(returncode=r.returncode,
                                     error=json.loads(r.stderr.strip().splitlines()[-1]),
                                     out_created=o.exists())
        # 2) corrupt DB -> exit 3
        bad_db = work / "corrupt.db"
        bad_db.write_text("not a sqlite database", encoding="utf-8")
        bid = sha(bad_db)
        cp_ok = work / "ok.json"
        cp_ok.write_text(json.dumps(make_config(asof)), encoding="utf-8")
        o2 = work / "out_db"
        r2 = run(["--db", bad_db, "--asof", asof, "--config", cp_ok, "--out", o2, "--skip-xg3"])
        out["corrupt_db"] = dict(returncode=r2.returncode,
                                 error=json.loads(r2.stderr.strip().splitlines()[-1]),
                                 out_created=o2.exists(), db_unchanged=sha(bad_db) == bid)
        # 3) frozen manifest mismatch -> exit 4
        target = work / "frozen.txt"
        target.write_text("frozen", encoding="utf-8")
        manifest = work / "manifest_bad.json"
        manifest.write_text(json.dumps({"base": str(work), "files": [
            {"path": "frozen.txt", "sha256": "0" * 64}]}), encoding="utf-8")
        o3 = work / "out_freeze"
        r3 = run(["--db", db, "--asof", asof, "--config", cp_ok, "--out", o3,
                  "--skip-xg3", "--freeze-manifest", manifest])
        out["freeze_mismatch"] = dict(returncode=r3.returncode,
                                      error=json.loads(r3.stderr.strip().splitlines()[-1]),
                                      out_created=o3.exists())
        # 4) matching manifest -> exit 0 and records freeze check
        good = work / "manifest_good.json"
        good.write_text(json.dumps({"base": str(work), "files": [
            {"path": "frozen.txt", "sha256": sha(target)}]}), encoding="utf-8")
        o4 = work / "out_good"
        r4 = run(["--db", db, "--asof", asof, "--config", cp_ok, "--out", o4,
                  "--skip-xg3", "--freeze-manifest", good])
        meta = json.loads((o4 / "run_meta.json").read_text(encoding="utf-8")) if o4.exists() else {}
        out["matching_manifest"] = dict(returncode=r4.returncode,
                                        freeze_manifest_count=(meta.get("freeze_manifest") or {}).get("count"),
                                        frozen_formula_count=(meta.get("frozen_formula_check") or {}).get("count"),
                                        db_unchanged=sha(db) == pre,
                                        stderr_tail=r4.stderr[-500:])
        # 5) query_only blocks writes and leaves DB bytes intact
        con = connect_ro(db)
        query_only = con.execute("PRAGMA query_only").fetchone()[0]
        write_blocked = False
        try:
            con.execute("CREATE TABLE should_fail(x INTEGER)")
        except sqlite3.OperationalError:
            write_blocked = True
        con.close()
        out["query_only"] = dict(flag=int(query_only), write_blocked=write_blocked,
                                 db_unchanged=sha(db) == pre)
        out["all_ok"] = bool(
            out["invalid_window"]["returncode"] == 2
            and out["invalid_window"]["error"]["error_code"] == "CONFIG_INVALID_WINDOW"
            and not out["invalid_window"]["out_created"]
            and out["corrupt_db"]["returncode"] == 3
            and out["corrupt_db"]["error"]["error_code"] == "DB_READONLY_OPEN_FAILED"
            and out["corrupt_db"]["db_unchanged"]
            and out["freeze_mismatch"]["returncode"] == 4
            and out["freeze_mismatch"]["error"]["error_code"] == "FROZEN_HASH_MISMATCH"
            and out["matching_manifest"]["returncode"] == 0
            and out["matching_manifest"]["db_unchanged"]
            and out["query_only"]["write_blocked"] and out["query_only"]["db_unchanged"])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    out["generated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    out["tmp_removed"] = not work.exists()
    (ACCEPT / "error_contracts_r6.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
