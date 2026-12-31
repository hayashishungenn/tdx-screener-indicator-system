"""R8 Stage 5: rerun R7 19 regression tests and R8 gate regressions; record logs."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from r8_common import EVID, R8_VERSION, ROOT, now, run_cmd, sha256_file, write_json


def parse_unittest(log_text):
    m = re.search(r"Ran (\d+) tests? in ([0-9.]+)s", log_text)
    return dict(
        ran=int(m.group(1)) if m else None,
        elapsed_sec_reported=float(m.group(2)) if m else None,
        ok_tail=bool(re.search(r"\nOK\s*$", log_text)),
        skipped_lines=len(re.findall(r"\.\.\. skipped", log_text)),
        expected_failure_lines=len(re.findall(r"\.\.\. expected failure", log_text)),
        failure_lines=len(re.findall(r"^FAIL:", log_text, flags=re.M)),
        error_lines=len(re.findall(r"^ERROR:", log_text, flags=re.M)),
        ok_lines=len(re.findall(r"\.\.\. ok$", log_text, flags=re.M)),
    )


def main():
    suites = []
    # R7 existing 19 synthetic regression tests
    r7 = run_cmd([sys.executable, "-B", "-m", "unittest", "-v", "test_r6_fixes"],
                 cwd=ROOT / "research" / "backtest", timeout=600)
    r7_log = r7["stdout"] + r7["stderr"]
    (EVID / "regression_r7_19.txt").write_text(r7_log, encoding="utf-8")
    r7_parse = parse_unittest(r7_log)
    suites.append(dict(
        suite="R7_existing_19_test_r6_fixes", command=r7["command"], cwd=r7["cwd"],
        returncode=r7["returncode"], elapsed_sec=r7["elapsed_sec"], **r7_parse,
        expected_count=19, count_matches=bool(r7_parse["ran"] == 19),
        passed=bool(r7["returncode"] == 0 and r7_parse["ok_tail"]
                    and r7_parse["ran"] == 19 and r7_parse["failure_lines"] == 0
                    and r7_parse["error_lines"] == 0 and r7_parse["skipped_lines"] == 0),
        log="evidence/v2.5.0-R8/regression_r7_19.txt",
        log_sha256=sha256_file(EVID / "regression_r7_19.txt"),
        evidence_state="真实"))
    # R8 new gate tests
    r8 = run_cmd([sys.executable, "-B", "-m", "unittest", "-v", "test_r8_gates"],
                 cwd=ROOT / "scripts", timeout=600)
    r8_log = r8["stdout"] + r8["stderr"]
    (EVID / "regression_r8_gates.txt").write_text(r8_log, encoding="utf-8")
    r8_parse = parse_unittest(r8_log)
    suites.append(dict(
        suite="R8_new_gate_regressions", command=r8["command"], cwd=r8["cwd"],
        returncode=r8["returncode"], elapsed_sec=r8["elapsed_sec"], **r8_parse,
        expected_count=None, count_matches=True,
        passed=bool(r8["returncode"] == 0 and r8_parse["ok_tail"]
                    and (r8_parse["ran"] or 0) >= 6
                    and r8_parse["failure_lines"] == 0 and r8_parse["error_lines"] == 0
                    and r8_parse["skipped_lines"] == 0),
        log="evidence/v2.5.0-R8/regression_r8_gates.txt",
        log_sha256=sha256_file(EVID / "regression_r8_gates.txt"),
        evidence_state="真实"))
    out = dict(
        generated_at=now(), research_version=R8_VERSION, status="HOLD / Research Only",
        r7_existing_count_expected=19,
        r7_passed=suites[0]["passed"], r8_passed=suites[1]["passed"],
        total_passed=int(suites[0]["passed"]) + int(suites[1]["passed"]),
        total_failed=int(not suites[0]["passed"]) + int(not suites[1]["passed"]),
        blocked=0,
        suites=suites,
        r8_gate_test_coverage=[
            "缺失ST时点失败关闭", "缺失融资融券资格失败关闭", "缺失流通股本失败关闭",
            "规则生效期防误套(2026限价/两融披露/印花税/过户费)",
            "合成数据防冒充真实证据", "四态标签严格校验", "PBO/DSR前提不足拒算",
            "只读数据库防写入保护",
        ],
        all_ok=bool(suites[0]["passed"] and suites[1]["passed"]),
    )
    write_json(EVID / "regression_summary.json", out)
    print("R8 Stage5 written:", EVID / "regression_summary.json")
    print("R7 19 tests:", r7_parse["ran"], "ok:", suites[0]["passed"], "rc:", r7["returncode"])
    print("R8 gate tests:", r8_parse["ran"], "ok:", suites[1]["passed"], "rc:", r8["returncode"])
    return 0 if out["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
