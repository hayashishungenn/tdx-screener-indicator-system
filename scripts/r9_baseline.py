"""R9 baseline: task hash, freeze checks, target file hashes, DB SHA and resource snapshot."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from r8_common import now, read_json, resource_snapshot, sha256_file, verify_manifest, write_json

TASK = ROOT / "docs" / "2026-12-29-v2.5.0-R9-Helium-Medium-最终低内存优化任务书.md"
EXPECTED_TASK_SHA = "5c152cfa035981ab87347b44ef896006f330c848ff015dad4951ab616d3f2c33"
EVID = ROOT / "evidence"
DB = Path(r"D:\Projects\stockdata\a_share_prices.db")
TARGET_FILES = [
    "research/backtest/data.py",
    "research/backtest/runner.py",
    "research/backtest/walkforward.py",
    "research/backtest/test_r6_fixes.py",
    "research/backtest/test_r9_low_memory.py",
    "scripts/test_r8_gates.py",
]


def git(args):
    p = subprocess.run(["git", "-C", str(ROOT)] + args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return p.stdout.strip()


def main():
    task_sha = sha256_file(TASK)
    files = []
    for relp in TARGET_FILES:
        p = ROOT / relp
        files.append(dict(path=relp, exists=p.exists(),
                          bytes=p.stat().st_size if p.exists() else None,
                          lines=(len(p.read_text(encoding="utf-8").splitlines()) if p.exists() else None),
                          sha256=sha256_file(p) if p.exists() else None))
    man_r7 = verify_manifest(ROOT / "evidence/v2.5.0-R7", ROOT / "evidence/v2.5.0-R7/manifest_sha256.json")
    man_r8 = verify_manifest(ROOT / "evidence/v2.5.0-R8", ROOT / "evidence/v2.5.0-R8/r8_manifest_sha256.json")
    resume_dir = ROOT / "evidence/v2.5.0-R8-resume-20261229"
    man_resume = verify_manifest(resume_dir, resume_dir / "r8_cont_manifest_sha256.json") \
        if (resume_dir / "r8_cont_manifest_sha256.json").exists() else dict(total=0, matched=0, mismatched=0, missing=0, all_match=False)
    db_st = DB.stat()
    db_sha = sha256_file(DB)
    db_st2 = DB.stat()
    resource = resource_snapshot()
    out = dict(
        generated_at=now(), research_version="v2.5.0-R9",
        task_book=dict(path=TASK.relative_to(ROOT).as_posix(), bytes=TASK.stat().st_size,
                       sha256=task_sha, expected=EXPECTED_TASK_SHA,
                       matches=task_sha.lower() == EXPECTED_TASK_SHA.lower()),
        status="HOLD / Research Only",
        git=dict(branch=git(["branch", "--show-current"]), head=git(["rev-parse", "HEAD"]),
                 status_short=git(["status", "--short"]),
                 worktrees=git(["worktree", "list", "--porcelain"])),
        target_files_before=files,
        freezes=dict(
            r7=dict(total=man_r7["total"], matched=man_r7["matched"], all_match=man_r7["all_match"]),
            r8=dict(total=man_r8["total"], matched=man_r8["matched"], all_match=man_r8["all_match"]),
            r8_resume=dict(total=man_resume["total"], matched=man_resume["matched"],
                           all_match=man_resume["all_match"]),
        ),
        database=dict(path=str(DB), bytes=db_st.st_size, mtime_epoch=db_st.st_mtime,
                      sha256=db_sha, side_files_present=[
                          str(DB) + s for s in ("-wal", "-shm", "-journal")
                          if Path(str(DB) + s).exists()],
                      stat_unchanged=(db_st.st_size == db_st2.st_size
                                      and abs(db_st.st_mtime - db_st2.st_mtime) < 1e-6),
                      evidence_state="真实"),
        resource=resource,
        commands=dict(
            r7_19=[sys.executable, "-B", "-m", "unittest", "-v", "test_r6_fixes"],
            r8_15=[sys.executable, "-B", "-m", "unittest", "-v", "test_r8_gates"],
            r9_unit=[sys.executable, "-B", "-m", "unittest", "-v", "test_r9_low_memory"],
        ),
    )
    write_json(EVID / "v2.5.0-R9-baseline.json", out)
    print("R9 baseline written:", EVID / "v2.5.0-R9-baseline.json")
    print("task sha match:", out["task_book"]["matches"],
          "| R7:", man_r7["matched"], "/", man_r7["total"],
          "| R8:", man_r8["matched"], "/", man_r8["total"],
          "| resume:", man_resume["matched"], "/", man_resume["total"])
    print("DB sha:", db_sha[:16], "bytes:", db_st.st_size, "stat unchanged:", out["database"]["stat_unchanged"])
    print("Available GiB:", resource["available_gib"], "| other heavy:", len(resource["other_heavy_backtests"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
