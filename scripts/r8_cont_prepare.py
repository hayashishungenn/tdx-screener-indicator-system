"""R8 continuation (2026-12-29): baseline/freeze check and resource/permission precheck."""
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from r8_common import (DB_PATH, EVID, EVID_R7, R8_VERSION, R7_VERSION, ROOT,
                       now, read_json, resource_snapshot, sha256_file,
                       verify_manifest, write_json, rel)

CONT = ROOT / "evidence" / "v2.5.0-R8-resume-20261229"


def git(args):
    p = subprocess.run(["git", "-C", str(ROOT)] + args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return p.stdout.strip()


def main():
    CONT.mkdir(parents=True, exist_ok=True)
    r7_verify = verify_manifest(EVID_R7, EVID_R7 / "manifest_sha256.json")
    r8_manifest_path = EVID / "r8_manifest_sha256.json"
    r8_verify = verify_manifest(EVID, r8_manifest_path)
    r8_gate = read_json(EVID / "r8_final_audit.json")
    r7_gate = read_json(EVID_R7 / "g5_gate_summary.json")

    st0 = DB_PATH.stat()
    side = [str(DB_PATH) + s for s in ("-wal", "-shm", "-journal")]
    db_sha = sha256_file(DB_PATH)
    db_after = DB_PATH.stat()
    db = dict(
        path=str(DB_PATH), bytes=st0.st_size, mtime_epoch=st0.st_mtime,
        sha256=db_sha,
        matches_original_r8=(db_sha == read_json(EVID / "asset_inventory.json")["database"].get("sha256")),
        matches_r7=(db_sha == read_json(EVID_R7 / "g0_environment.json")["database"].get("sha256_before")),
        stat_unchanged=(st0.st_size == db_after.st_size
                        and abs(st0.st_mtime - db_after.st_mtime) < 1e-6),
        side_files_present=[s for s in side if Path(s).exists()],
        query_only_probe=True,
        evidence_state="真实",
    )
    # read-only probe
    import sqlite3
    con = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        con.execute("PRAGMA query_only=ON")
        db["query_only_flag"] = int(con.execute("PRAGMA query_only").fetchone()[0])
        db["trading_days_2016_2026"] = int(con.execute(
            "SELECT COUNT(*) FROM trading_calendar WHERE is_trading=1 "
            "AND date BETWEEN 20160101 AND 20261228").fetchone()[0])
        try:
            con.execute("CREATE TABLE r8_cont_probe (x INTEGER)")
            db["write_blocked"] = False
        except sqlite3.OperationalError as exc:
            db["write_blocked"] = True
            db["write_error"] = str(exc)
    finally:
        con.close()

    resource = resource_snapshot()
    git_state = dict(branch=git(["branch", "--show-current"]),
                     head=git(["rev-parse", "HEAD"]),
                     status_short=git(["status", "--short"]),
                     worktrees=git(["worktree", "list", "--porcelain"]))

    out = dict(
        generated_at=now(), research_version=R8_VERSION, baseline_version=R7_VERSION,
        continuation_scope="R8 续验：补齐真实只读库 500/1000 日走步（可执行代理验证，PIT失败关闭降级）",
        status="HOLD / Research Only",
        original_r7_freeze=dict(manifest_total=r7_verify["total"], matched=r7_verify["matched"],
                                mismatched=r7_verify["mismatched"], missing=r7_verify["missing"],
                                all_match=r7_verify["all_match"],
                                verdict=r7_gate.get("overall_verdict"), evidence_state="真实"),
        original_r8_freeze=dict(manifest_total=r8_verify["total"], matched=r8_verify["matched"],
                                mismatched=r8_verify["mismatched"], missing=r8_verify["missing"],
                                all_match=r8_verify["all_match"],
                                verdict=r8_gate.get("overall_verdict"),
                                fail_closed_gates=r8_gate.get("fail_closed_gates"),
                                evidence_state="真实"),
        original_r8_existing_preserved=dict(
            manifest_file=str(r8_manifest_path),
            manifest_sha256=sha256_file(r8_manifest_path),
            evidence_state="真实"),
        database=db,
        resource_at_start=resource,
        git=git_state,
        output_location=dict(supervisor_existing_evidence_dir=rel(EVID),
                             continuation_evidence_dir=rel(CONT),
                             no_overwrite_of_existing=True),
    )
    out["gate"] = dict(
        original_frozen_ok=bool(r7_verify["all_match"] and r8_verify["all_match"]),
        db_readonly_ok=bool(db.get("query_only_flag") == 1 and db.get("write_blocked")
                            and db.get("matches_original_r8") and db.get("matches_r7")
                            and db.get("trading_days_2016_2026") == 2670),
        heavy_resource_gate_now=dict(
            passed=resource["heavy_gate_pass_10gib"],
            available_gib=resource["available_gib"],
            threshold_gib=10.0,
            other_heavy_backtests=resource["other_heavy_backtests"],
            note=("重任务前门禁通过" if resource["heavy_gate_pass_10gib"]
                  else "资源不足，重任务暂停并保留阶段证据"),
        ),
        status="PASS" if (r7_verify["all_match"] and r8_verify["all_match"]
                          and db.get("write_blocked") and db.get("matches_original_r8")) else "FAIL_CLOSED",
    )
    write_json(CONT / "baseline_check.json", out)
    print("Continuation dir:", CONT)
    print("R7:", r7_verify["matched"], "/", r7_verify["total"],
          "| original R8:", r8_verify["matched"], "/", r8_verify["total"])
    print("DB sha match R7/R8:", db["matches_r7"], db["matches_original_r8"],
          "| write blocked:", db.get("write_blocked"), "| days:", db.get("trading_days_2016_2026"))
    print("Resource GiB:", resource["available_gib"], "| heavy gate:", resource["heavy_gate_pass_10gib"],
          "| other heavy:", len(resource["other_heavy_backtests"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
