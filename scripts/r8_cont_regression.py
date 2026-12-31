"""R8 continuation: rerun existing 34 regressions (R7 19 + R8 15) into continuation logs."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from r8_common import ROOT, now, run_cmd, sha256_file, write_json

CONT = ROOT / "evidence" / "v2.5.0-R8-resume-20261229"


def parse(log_text):
    m = re.search(r"Ran (\d+) tests? in ([0-9.]+)s", log_text)
    return dict(ran=int(m.group(1)) if m else None,
                elapsed_reported=float(m.group(2)) if m else None,
                ok_tail=bool(re.search(r"\nOK\s*$", log_text)),
                ok_lines=len(re.findall(r"\.\.\. ok$", log_text, flags=re.M)),
                skipped_lines=len(re.findall(r"\.\.\. skipped", log_text)),
                failure_lines=len(re.findall(r"^FAIL:", log_text, flags=re.M)),
                error_lines=len(re.findall(r"^ERROR:", log_text, flags=re.M)))


def one(name, cwd, module, out_name):
    res = run_cmd([sys.executable, "-B", "-m", "unittest", "-v", module],
                  cwd=cwd, timeout=600)
    log = res["stdout"] + res["stderr"]
    p = CONT / out_name
    p.write_text(log, encoding="utf-8")
    parsed = parse(log)
    return dict(name=name, command=res["command"], cwd=str(cwd),
                returncode=res["returncode"], elapsed_sec=res["elapsed_sec"],
                **parsed, log_file=out_name, log_sha256=sha256_file(p),
                passed=bool(res["returncode"] == 0 and parsed["ok_tail"]
                            and parsed["failure_lines"] == 0 and parsed["error_lines"] == 0
                            and parsed["skipped_lines"] == 0),
                evidence_state="真实")


def main():
    CONT.mkdir(parents=True, exist_ok=True)
    suites = [
        one("R7_19_test_r6_fixes", ROOT / "research" / "backtest",
            "test_r6_fixes", "continuation_regression_r7_19.txt"),
        one("R8_15_gate_regressions", ROOT / "scripts",
            "test_r8_gates", "continuation_regression_r8_gates.txt"),
    ]
    total = sum(s["ran"] or 0 for s in suites)
    out = dict(generated_at=now(), research_version="v2.5.0-R8",
               continuation_version="v2.5.0-R8-resume-20261229",
               status="HOLD / Research Only", suites=suites,
               total_ran=total, total_expected=34,
               all_passed=all(s["passed"] for s in suites) and total == 34,
               evidence_state="真实")
    write_json(CONT / "continuation_regression_summary.json", out)
    print("Continuation regression: total ran", total, "all passed:", out["all_passed"])
    for s in suites:
        print(s["name"], s["ran"], "ok:", s["passed"], "rc:", s["returncode"])
    return 0 if out["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
