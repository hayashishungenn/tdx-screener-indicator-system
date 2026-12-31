"""Shared helpers for v2.5.0-R8 research quality and point-in-time evidence gates."""
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
R8_VERSION = "v2.5.0-R8"
R7_VERSION = "v2.5.0-R7"
EVID = ROOT / "evidence" / "v2.5.0-R8"
EVID_R7 = ROOT / "evidence" / "v2.5.0-R7"
R6_ACC = ROOT / "docs" / "2026-12-28-v2.5.0-R6-acceptance"
DB_PATH = Path(r"D:\Projects\stockdata\a_share_prices.db")
R8_TASK_BOOK = ROOT / "docs" / "2026-12-29-v2.5.0-R8-Helium-Medium-研究与开发任务书.md"
EVIDENCE_STATES = ("真实", "合成", "未知", "未测试")
TOP_DIRS = ["docs", "evidence", "reports", "research", "scripts",
            "01_个股与ETF指标", "02_指数指标", "03_选股策略"]


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def sha256_file(path, chunk_size=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str) + "\n",
                    encoding="utf-8")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def run_cmd(cmd, cwd=None, env=None, timeout=None):
    e = dict(os.environ)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    e["PYTHONIOENCODING"] = "utf-8"
    if env:
        e.update(env)
    t0 = time.time()
    proc = subprocess.run(cmd, cwd=str(cwd or ROOT), env=e, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return dict(command=[str(x) for x in cmd], cwd=str(cwd or ROOT),
                returncode=proc.returncode, elapsed_sec=round(time.time() - t0, 3),
                stdout=proc.stdout, stderr=proc.stderr)


def rel(path):
    p = Path(path)
    try:
        return p.relative_to(ROOT).as_posix()
    except ValueError:
        return str(p)


def resource_snapshot():
    out = dict(captured_at=now(), available_gib=None, total_gib=None,
               used_percent=None, other_heavy_backtests=[], source="psutil")
    try:
        import psutil
        vm = psutil.virtual_memory()
        out["available_gib"] = round(vm.available / (1024 ** 3), 3)
        out["total_gib"] = round(vm.total / (1024 ** 3), 3)
        out["used_percent"] = round(vm.percent, 2)
        me = os.getpid()
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                info = proc.info
                if "python" not in (info.get("name") or "").lower():
                    continue
                if info.get("pid") == me:
                    continue
                cmd = " ".join(str(x) for x in (info.get("cmdline") or []))
                low = cmd.lower()
                if any(x in low for x in ("research_cli.py", "sector-rotation", "backtest")):
                    out["other_heavy_backtests"].append(dict(
                        pid=info.get("pid"), cmdline=cmd[:300]))
            except Exception:
                continue
    except Exception as exc:
        out["source"] = "unavailable"
        out["error"] = repr(exc)
    out["heavy_gate_pass_10gib"] = bool(
        out["available_gib"] is not None and out["available_gib"] >= 10.0
        and not out["other_heavy_backtests"])
    return out


def verify_manifest(base_dir, manifest_path):
    man = read_json(manifest_path)
    rows = []
    matched = mismatched = missing = 0
    for item in man.get("files", []):
        relp = item["path"]
        p = Path(base_dir) / relp
        if not p.exists():
            rows.append(dict(path=relp, status="missing", expected=item["sha256"]))
            missing += 1
            continue
        actual = sha256_file(p)
        ok = actual == item["sha256"]
        rows.append(dict(path=relp, status="match" if ok else "mismatch",
                         expected=item["sha256"], actual=actual,
                         bytes=p.stat().st_size))
        matched += int(ok)
        mismatched += int(not ok)
    return dict(manifest=str(manifest_path), manifest_sha256=sha256_file(manifest_path),
                total=len(man.get("files", [])), matched=matched, mismatched=mismatched,
                missing=missing,
                all_match=bool(mismatched == 0 and missing == 0 and len(man.get("files", [])) > 0),
                rows=rows)
