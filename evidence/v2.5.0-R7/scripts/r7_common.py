"""Shared helpers for the v2.5.0-R7 read-only methodology validation."""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
EVID = ROOT / "evidence" / "v2.5.0-R7"
R6 = ROOT / "docs" / "2026-12-28-v2.5.0-R6-acceptance"
R6_RUNS = R6 / "runs"
DB_PATH = Path(r"D:\Projects\stockdata\a_share_prices.db")
TASK_BOOK = ROOT / "docs" / "通达信选股与指标-v2.5.0-R7-开发任务书.md"
HEAVY_MEMORY_THRESHOLD_GIB = 10.0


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
    import subprocess
    e = dict(os.environ)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    e["PYTHONIOENCODING"] = "utf-8"
    if env:
        e.update(env)
    t0 = time.time()
    proc = subprocess.run(cmd, cwd=str(cwd or ROOT), env=e, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return dict(
        command=[str(x) for x in cmd],
        cwd=str(cwd or ROOT),
        returncode=proc.returncode,
        elapsed_sec=round(time.time() - t0, 3),
        stdout=proc.stdout,
        stderr=proc.stderr,
    )


def _is_heavy_cmdline(cmdline):
    text = " ".join(str(x) for x in (cmdline or [])).lower()
    if not text:
        return False
    markers = ("research_cli.py", "sector-rotation", "backtest", "portfolio")
    if "blender_mcp" in text or "cad-mcp" in text or "kicad" in text:
        return False
    return any(m in text for m in markers)


def resource_snapshot():
    """Available RAM and other running heavy backtest processes (read-only)."""
    out = dict(
        captured_at=now(),
        threshold_gib=HEAVY_MEMORY_THRESHOLD_GIB,
        source="psutil",
        available_gib=None,
        total_gib=None,
        used_percent=None,
        other_python_processes=[],
        other_heavy_backtests=[],
        heavy_gate_pass=False,
        heavy_gate_reason="",
    )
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
                name = (info.get("name") or "").lower()
                if "python" not in name:
                    continue
                if info.get("pid") == me:
                    continue
                cmd = info.get("cmdline") or []
                rss_mb = None
                try:
                    rss_mb = round(proc.memory_info().rss / (1024 ** 2), 2)
                except Exception:
                    pass
                text = " ".join(str(x) for x in cmd)
                item = dict(pid=info.get("pid"), name=info.get("name"),
                            rss_mb=rss_mb, cmdline=text[:300])
                out["other_python_processes"].append(item)
                if _is_heavy_cmdline(cmd):
                    out["other_heavy_backtests"].append(item)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except Exception as exc:
        out["source"] = "psutil_unavailable"
        out["error"] = repr(exc)

    reasons = []
    if out["available_gib"] is None:
        reasons.append("available memory not measurable")
    elif out["available_gib"] < HEAVY_MEMORY_THRESHOLD_GIB:
        reasons.append(
            f"available memory {out['available_gib']:.3f} GiB < "
            f"{HEAVY_MEMORY_THRESHOLD_GIB:.1f} GiB threshold")
    if out["other_heavy_backtests"]:
        pids = ",".join(str(x["pid"]) for x in out["other_heavy_backtests"])
        reasons.append(f"other heavy backtest process(es) active: {pids}")
    out["heavy_gate_pass"] = not reasons
    out["heavy_gate_reason"] = "ok" if not reasons else "; ".join(reasons)
    return out
