"""Run all R6 unit test suites with -B and write per-suite logs + summary."""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ACCEPT = Path(__file__).resolve().parents[1]
OUT = ACCEPT / "test_logs_r6"

SUITES = [
    ("scripts", "test_tdx_engine"),
    ("scripts", "test_backtest_external_entries"),
    ("scripts", "test_backtest_v22"),
    ("scripts", "test_backtest_v23"),
    ("scripts", "test_backtest_watch_pool"),
    ("scripts", "test_backtest_q4_limit_streaks"),
    ("scripts", "test_r1_tdx_engine"),
    ("research/weekly", "test_factors"),
    ("research/weekly", "test_risk"),
    ("research/weekly", "test_r1_factors_pit"),
    ("research/weekly/screen", "test_weekly_pool"),
    ("research/weekly/screen", "test_r1_fixes"),
    ("research/weekly/screen/mainboard", "test_strategy"),
    ("research/weekly/screen/mainboard", "test_backtest_truthfulness"),
    ("research/weekly/screen/mainboard", "test_r1_fixes"),
    ("research/backtest", "test_r1_portfolio"),
    ("research/backtest", "test_r1_causal_truncation"),
    ("research/backtest", "test_r1_indicators"),
    ("research/backtest", "test_r1_cli"),
    ("research/backtest", "test_r3_fixes"),
    ("research/backtest", "test_r3_cli"),
    ("research/backtest", "test_r5_fixes"),
    ("research/backtest", "test_r6_fixes"),
]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    results = []
    total_ran = 0
    all_ok = True
    t_all = time.time()
    for cwd_rel, module in SUITES:
        cwd = ROOT / cwd_rel
        cmd = [sys.executable, "-B", "-m", "unittest", "-v", module]
        t0 = time.time()
        proc = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace")
        log = proc.stdout + proc.stderr
        log_name = f"{cwd_rel.replace('/', '_')}__{module}.log"
        log_path = OUT / log_name
        log_path.write_text(log, encoding="utf-8")
        m = re.search(r"Ran (\d+) tests?", log)
        ran = int(m.group(1)) if m else 0
        skipped = len(re.findall(r"\.\.\. skipped", log))
        failures = len(re.findall(r"^FAIL:", log, flags=re.M))
        errors = len(re.findall(r"^ERROR:", log, flags=re.M))
        total_ran += ran
        ok = proc.returncode == 0
        all_ok = all_ok and ok
        results.append(dict(cwd=str(cwd), module=module, command=[str(x) for x in cmd],
                            returncode=proc.returncode, ran=ran, skipped=skipped,
                            failures=failures, errors=errors, ok=ok,
                            elapsed_sec=round(time.time() - t0, 3),
                            log=log_path.relative_to(ROOT).as_posix()))
        print(f"{cwd_rel}::{module}: rc={proc.returncode} ran={ran} skip={skipped} "
              f"fail={failures} err={errors} ok={ok} {time.time() - t0:.1f}s", flush=True)
    summary = dict(
        generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        python=sys.version, executable=sys.executable,
        suites=len(results), total_tests=total_ran,
        skipped=sum(r["skipped"] for r in results),
        failed=sum(r["failures"] + r["errors"] for r in results),
        all_ok=all_ok, elapsed_sec=round(time.time() - t_all, 2),
        results=results,
    )
    (ACCEPT / "test_summary_r6.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("suites", "total_tests", "skipped",
                                              "failed", "all_ok", "elapsed_sec")},
                     ensure_ascii=False))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
