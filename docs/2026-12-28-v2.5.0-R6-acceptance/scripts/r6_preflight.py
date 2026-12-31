"""R6 preflight / postflight evidence collector (research acceptance helper).

Read-only on the database and frozen formulas. Writes JSON evidence into the
R6 acceptance directory. Run with ``python -B``.
"""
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

FROZEN_FORMULAS = [
    "01_个股与ETF指标/01_个股穿越牛熊主图.txt",
    "01_个股与ETF指标/02_个股深坑超跌副图.txt",
    "01_个股与ETF指标/03_个股量价共振副图.txt",
    "01_个股与ETF指标/04_个股观察池评分_BYPF.txt",
    "02_指数指标/01_指数波浪缠论主图.txt",
    "02_指数指标/02_指数自适应深坑副图.txt",
    "03_选股策略/01_深坑重拳.txt",
    "03_选股策略/02_深坑波段底.txt",
    "03_选股策略/03_观察池选股.txt",
    "03_选股策略/04_急跌反包与极端深坑.txt",
]
PRESERVE = [
    "AGENTS.md",
    "research/weekly/2026-12-24-TDX-Helium-P0-时点复权与公式引擎整改任务书.md",
    "research/weekly/2026-12-24-主板选股回测真实性与周池任务书.md",
]
CANDIDATE_DIRS = [
    "candidate-2026-12-27-310a61b",
    "candidate-2026-12-27-v2.5.0-research",
    "candidate-2026-12-27-v2.5.0-r3",
    "candidate-2026-12-27-v2.5.0-r4",
]


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def db_snapshot():
    st = DB.stat()
    side = []
    for suffix in ("-wal", "-shm", "-journal"):
        p = Path(str(DB) + suffix)
        if p.exists():
            s = p.stat()
            side.append(dict(path=str(p), bytes=s.st_size,
                             mtime_epoch=round(s.st_mtime, 6),
                             sha256=sha256_file(p)))
    return dict(
        path=str(DB),
        bytes=st.st_size,
        mtime_local=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
        mtime_epoch=round(st.st_mtime, 6),
        sha256=sha256_file(DB),
        side_files=side,
        side_files_present=[x["path"] for x in side],
    )


def formula_snapshot():
    out = {}
    for rel in FROZEN_FORMULAS:
        p = ROOT / rel
        out[rel] = dict(bytes=p.stat().st_size, sha256=sha256_file(p))
    return {"count": len(out), "all_10_present": len(out) == 10, "files": out}


def preserve_snapshot():
    out = {}
    for rel in PRESERVE:
        p = ROOT / rel
        out[rel] = dict(exists=p.exists(), bytes=p.stat().st_size if p.exists() else None,
                        sha256=sha256_file(p) if p.exists() else None)
    docs_ledger = {}
    for p in sorted((ROOT / "docs").rglob("*")):
        if p.is_file() and "2026-12-28-v2.5.0-R6-acceptance" not in p.parts:
            rel = p.relative_to(ROOT).as_posix()
            docs_ledger[rel] = sha256_file(p)
    return {"files": out, "pre_existing_docs_files": docs_ledger}


def inventory():
    def scan(base, skip_dirs=()):
        files = 0
        total = 0
        pycache = 0
        for dp, dns, fns in os.walk(base):
            dns[:] = [d for d in dns if d != ".git"]
            if skip_dirs:
                dns[:] = [d for d in dns if os.path.relpath(os.path.join(dp, d), base) not in skip_dirs]
            for f in fns:
                p = os.path.join(dp, f)
                try:
                    total += os.path.getsize(p)
                except OSError:
                    continue
                files += 1
                if "__pycache__" in p.split(os.sep):
                    pycache += 1
        return dict(files=files, bytes=total, pycache_files=pycache)

    cand = {}
    for rel in CANDIDATE_DIRS:
        p = ROOT / rel
        if p.exists():
            cand[rel] = dict(exists=True, **scan(p))
        else:
            cand[rel] = dict(exists=False, files=0, bytes=0, pycache_files=0)
    try:
        branch = subprocess.run(["git", "-C", str(ROOT), "branch", "--show-current"],
                                capture_output=True, text=True).stdout.strip()
        head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip()
        status = subprocess.run(["git", "-C", str(ROOT), "status", "--short"],
                                capture_output=True, text=True).stdout.splitlines()
    except Exception as exc:  # pragma: no cover
        branch = head = None
        status = [f"error:{exc}"]
    return dict(
        generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        root=str(ROOT),
        git_branch=branch,
        git_head=head,
        git_status=status,
        main_tree_ex_candidates=scan(str(ROOT), skip_dirs=tuple(CANDIDATE_DIRS)),
        candidate_dirs=cand,
        candidate_total=dict(
            files=sum(v["files"] for v in cand.values()),
            bytes=sum(v["bytes"] for v in cand.values()),
        ),
        github_workflows_exists=(ROOT / ".github" / "workflows").exists(),
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["pre", "post"], required=True)
    args = ap.parse_args()
    ACCEPT.mkdir(parents=True, exist_ok=True)
    db = db_snapshot()
    formulas = formula_snapshot()
    preserved = preserve_snapshot()
    inv = inventory()
    suffix = "_r6.json"
    if args.stage == "pre":
        (ACCEPT / ("db_precheck" + suffix)).write_text(
            json.dumps(dict(generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                            read_only=True, db=db), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        (ACCEPT / ("frozen_formulas_pre_post" + suffix)).write_text(
            json.dumps(dict(generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                            stage="pre", formulas=formulas), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        (ACCEPT / "preserve_ledger_r6.json").write_text(
            json.dumps(dict(generated_at=time.strftime("%Y-%m-%d %H:%M:%S"), **preserved),
                       ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (ACCEPT / "inventory_before_r6.json").write_text(
            json.dumps(inv, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        pre_db = json.loads((ACCEPT / ("db_precheck" + suffix)).read_text(encoding="utf-8"))["db"]
        (ACCEPT / ("db_postcheck" + suffix)).write_text(
            json.dumps(dict(
                generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                read_only=True, db=db,
                pre_sha256=pre_db["sha256"], post_sha256=db["sha256"],
                db_unchanged=(pre_db["sha256"] == db["sha256"]
                              and pre_db["bytes"] == db["bytes"]
                              and pre_db["mtime_epoch"] == db["mtime_epoch"]
                              and pre_db["side_files_present"] == db["side_files_present"]),
            ), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        fp = ACCEPT / ("frozen_formulas_pre_post" + suffix)
        pre = json.loads(fp.read_text(encoding="utf-8"))
        pre_files = pre["formulas"]["files"]
        checks = []
        for rel in FROZEN_FORMULAS:
            cur = formulas["files"][rel]
            prev = pre_files[rel]
            checks.append(dict(path=rel, pre_sha256=prev["sha256"], post_sha256=cur["sha256"],
                               match=prev["sha256"] == cur["sha256"] and prev["bytes"] == cur["bytes"]))
        fp.write_text(json.dumps(dict(
            generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
            stage="post", formulas=formulas,
            pre_snapshot_generated_at=pre.get("generated_at"),
            comparisons=checks,
            matched_count=sum(1 for c in checks if c["match"]),
            all_10_identical=all(c["match"] for c in checks) and len(checks) == 10,
        ), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        pre_pres = json.loads((ACCEPT / "preserve_ledger_r6.json").read_text(encoding="utf-8"))
        pre_map = pre_pres.get("pre_existing_docs_files", {})
        post_map = preserved["pre_existing_docs_files"]
        changed_docs = [k for k in pre_map if post_map.get(k) != pre_map[k]]
        preserved_checks = {}
        for rel in PRESERVE:
            before = pre_pres["files"][rel]
            after = preserved["files"][rel]
            preserved_checks[rel] = dict(before_sha256=before["sha256"],
                                         after_sha256=after["sha256"],
                                         unchanged=before["sha256"] == after["sha256"])
        (ACCEPT / "preserve_postcheck_r6.json").write_text(json.dumps(dict(
            generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
            preserved=preserved_checks,
            pre_existing_docs_changed=changed_docs,
            all_preserved_unchanged=all(v["unchanged"] for v in preserved_checks.values())
            and not changed_docs,
        ), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (ACCEPT / "inventory_after_r6.json").write_text(
            json.dumps(inv, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(dict(stage=args.stage, db_sha256=db["sha256"], db_bytes=db["bytes"],
                          side_files=db["side_files_present"],
                          formulas_all_present=formulas["all_10_present"],
                          main_files=inv["main_tree_ex_candidates"]["files"],
                          main_bytes=inv["main_tree_ex_candidates"]["bytes"],
                          candidate_total=inv["candidate_total"]),
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
