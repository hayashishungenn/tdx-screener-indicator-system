"""Run one real read-only CLI acceptance run (20261225 or 20261228)."""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ACCEPT = Path(__file__).resolve().parents[1]
DB = Path(r"D:\Projects\stockdata\a_share_prices.db")
CLI = ROOT / "research_cli.py"


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def db_snapshot(full_hash=False):
    st = DB.stat()
    side = []
    for suffix in ("-wal", "-shm", "-journal"):
        p = Path(str(DB) + suffix)
        if p.exists():
            s = p.stat()
            side.append(dict(path=str(p), bytes=s.st_size,
                             mtime_epoch=round(s.st_mtime, 6),
                             sha256=sha256_file(p)))
    return dict(path=str(DB), bytes=st.st_size,
                mtime_local=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
                mtime_epoch=round(st.st_mtime, 6),
                sha256=(sha256_file(DB) if full_hash else None),
                side_files=side, side_files_present=[x["path"] for x in side])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--asof", type=int, required=True)
    ap.add_argument("--full-hash", action="store_true")
    args = ap.parse_args()
    asof = int(args.asof)
    run_dir = ACCEPT / "runs" / f"real_{asof}"
    record_path = ACCEPT / "runs" / f"real_{asof}.record.json"
    log_path = ACCEPT / "runs" / f"real_{asof}.stdout.log"
    if run_dir.exists():
        print("refusing: output already exists", run_dir)
        return 2
    if log_path.exists():
        log_path.unlink()
    cfg = ACCEPT / f"config_r6_{asof}.json"
    manifest = ACCEPT / "freeze_manifest_r6.json"
    pre = db_snapshot(full_hash=args.full_hash)
    cmd = [sys.executable, "-B", str(CLI), "--db", str(DB), "--asof", str(asof),
           "--config", str(cfg), "--out", str(run_dir),
           "--freeze-manifest", str(manifest)]
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    t0 = time.time()
    with open(log_path, "w", encoding="utf-8") as logfh:
        proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env, stdout=logfh,
                                stderr=subprocess.STDOUT)
        rc = proc.wait()
        elapsed = round(time.time() - t0, 2)
        logfh.write(f"\nEXIT_CODE={rc}\n")
    post = db_snapshot(full_hash=args.full_hash)
    unchanged = (pre["bytes"] == post["bytes"]
                 and pre["mtime_epoch"] == post["mtime_epoch"]
                 and pre["side_files_present"] == post["side_files_present"])
    if args.full_hash:
        unchanged = unchanged and pre["sha256"] == post["sha256"]
    outputs = []
    if run_dir.exists():
        for p in sorted(run_dir.iterdir()):
            if p.is_file():
                outputs.append(dict(rel=p.name, bytes=p.stat().st_size,
                                    sha256=sha256_file(p)))
    record = dict(
        generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        command=cmd, cwd=str(ROOT), returncode=rc, elapsed_sec=elapsed,
        db_pre=pre, db_post=post, db_unchanged=unchanged,
        log_path=str(log_path), output_count=len(outputs), outputs=outputs,
    )
    record_path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    print(json.dumps(dict(asof=asof, returncode=rc, elapsed_sec=elapsed,
                          db_unchanged=unchanged, output_count=len(outputs)),
                     ensure_ascii=False))
    return 0 if rc == 0 and unchanged else 1


if __name__ == "__main__":
    raise SystemExit(main())
