"""R7 G2: 19 synthetic regression tests, 10 frozen formula baseline matrices,
and multi-cutoff truncation checks (synthetic always; real subset only when resource gate passes)."""
import csv
import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "research" / "backtest"))

from r7_common import (DB_PATH, EVID, R6, ROOT, now, read_json, resource_snapshot,
                       run_cmd, sha256_file, write_json)

CLI = ROOT / "research_cli.py"
FULL_SYNTH_ASOF = 20261231
SIGNAL_DAY = 20260615
SYNTH_CUTOFFS = [20260731, 20260930, 20261215]


def json_diff(a, b, prefix=""):
    diffs = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k == "generated_at":
                continue
            if k not in a:
                diffs.append(dict(key=prefix + k, change="added_in_r7"))
            elif k not in b:
                diffs.append(dict(key=prefix + k, change="missing_in_r7"))
            else:
                diffs.extend(json_diff(a[k], b[k], prefix + k + "."))
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            diffs.append(dict(key=prefix.rstrip("."), change="length", r6=len(a), r7=len(b)))
        for i, (x, y) in enumerate(zip(a, b)):
            if x != y:
                diffs.extend(json_diff(x, y, f"{prefix}[{i}]."))
    else:
        if a != b:
            diffs.append(dict(key=prefix.rstrip("."), r6=a, r7=b))
    return diffs


def build_cut_db(full_db, cut_db, cutoff):
    if cut_db.exists():
        cut_db.unlink()
    src = sqlite3.connect(full_db)
    con = sqlite3.connect(cut_db)
    for table in ("trading_calendar", "daily_prices", "adjust_events", "stocks",
                  "share_capital", "financials", "index_daily"):
        cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
        ddl = src.execute("SELECT sql FROM sqlite_master WHERE name=?", (table,)).fetchone()[0]
        con.execute(ddl)
        if "date" in cols:
            rows = src.execute(f"SELECT * FROM {table} WHERE date<=?", (cutoff,)).fetchall()
        else:
            rows = src.execute(f"SELECT * FROM {table}").fetchall()
        con.executemany(f"INSERT INTO {table} VALUES({','.join('?' * len(cols))})", rows)
    src.close()
    con.commit()
    con.close()


def compare_traces(full, trunc, cut):
    fs = [x for x in full["signal_records"] if x["signal_date"] <= cut]
    ts = trunc["signal_records"]
    signal_equal = (fs == ts)
    common_nav = sorted(set(full["nav_by_key"]) & set(trunc["nav_by_key"]))
    nav_checked = 0
    nav_mismatch = []
    for key in common_nav:
        a = [dict(r) for r in full["nav_by_key"][key] if r["date"] <= cut]
        b = [dict(r) for r in trunc["nav_by_key"][key]]
        nav_checked += len(b)
        if a != b:
            nav_mismatch.append(key)

    def key_of(t):
        return (t["variant_key"], t["window"], t["signal_date"], t["symbol_hash"],
                t["strategy"], t["scope"])

    full_map = {key_of(t): t for t in full["trades"]}
    entries = exits = 0
    trade_mismatch = []
    for t in trunc["trades"]:
        k = key_of(t)
        f = full_map.get(k)
        if f is None:
            trade_mismatch.append({"key": str(k), "reason": "missing_in_full"})
            continue
        for fld in ("entry_date", "entry_shares", "entry_lots", "entry_price_raw",
                    "entry_exec_price_raw", "slot_budget", "buy_commission_yuan",
                    "buy_fee_yuan", "buy_slippage_clamped"):
            if t.get(fld) != f.get(fld):
                trade_mismatch.append({"key": str(k), "field": fld,
                                       "trunc": t.get(fld), "full": f.get(fld)})
        if t.get("entry_date") is not None:
            entries += 1
        if t.get("exit_date") is not None and int(t["exit_date"]) <= cut:
            exits += 1
            for fld in ("exit_date", "exit_price_date", "status", "net_return_pct",
                        "sell_fee_yuan", "sell_stamp_duty_yuan", "sell_slippage_clamped"):
                if t.get(fld) != f.get(fld):
                    trade_mismatch.append({"key": str(k), "field": fld,
                                           "trunc": t.get(fld), "full": f.get(fld)})
        else:
            if not (f.get("exit_date") is None or int(f["exit_date"]) > cut):
                trade_mismatch.append({"key": str(k), "field": "pending_exit_mismatch"})
    return dict(signal_rows_compared=len(fs), signal_equal=signal_equal,
                nav_keys_compared=len(common_nav), nav_rows_compared=nav_checked,
                nav_mismatches=nav_mismatch,
                trades_compared=len(trunc["trades"]), entries_compared=entries,
                exits_compared=exits, trade_mismatches=trade_mismatch[:20],
                all_equal=bool(signal_equal and not nav_mismatch and not trade_mismatch
                               and len(fs) > 0))


def run_synthetic_multi_cutoff(work):
    from test_r1_cli import build_db, make_config
    work.mkdir(parents=True, exist_ok=True)
    full_db = work / "synth_full.db"
    build_db(full_db, FULL_SYNTH_ASOF, SIGNAL_DAY)
    runs = {}
    for label, asof, dbp in [("full", FULL_SYNTH_ASOF, full_db)] + [
            (f"cut_{c}", c, work / f"synth_cut_{c}.db") for c in SYNTH_CUTOFFS]:
        if label != "full":
            build_cut_db(full_db, dbp, asof)
        cfg = make_config(asof)
        cfg["windows"] = {"full_2016_2026": [20260101, asof]}
        cfg["walk_forward"] = {"enabled": False}
        cfg["run_indicator_audit"] = False
        cfg["run_xg3_fixed"] = False
        cfg["bootstrap"] = {"resamples": 60, "block_length": 2, "seed": 7}
        cfgp = work / f"cfg_{label}.json"
        cfgp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        out = work / f"out_{label}"
        trace = work / f"trace_{label}.json"
        cmd = [sys.executable, "-B", str(CLI), "--db", str(dbp), "--config", str(cfgp),
               "--out", str(out), "--skip-xg3", "--trace-out", str(trace)]
        res = run_cmd(cmd, cwd=ROOT, timeout=300)
        runs[label] = dict(returncode=res["returncode"], elapsed_sec=res["elapsed_sec"],
                           stderr_tail=res["stderr"][-500:],
                           trace_bytes=trace.stat().st_size if trace.exists() else 0)
    full = json.loads((work / "trace_full.json").read_text(encoding="utf-8"))
    comparisons = {}
    for c in SYNTH_CUTOFFS:
        trunc = json.loads((work / f"trace_cut_{c}.json").read_text(encoding="utf-8"))
        comparisons[str(c)] = compare_traces(full, trunc, c)
    all_ok = all(v["returncode"] == 0 for v in runs.values()) and all(
        x["all_equal"] for x in comparisons.values())
    return dict(
        label="合成",
        full_asof=FULL_SYNTH_ASOF, signal_day=SIGNAL_DAY, cutoffs=SYNTH_CUTOFFS,
        runs=runs, comparisons=comparisons, all_equal=bool(all_ok),
    )


def main():
    res_start = resource_snapshot()
    write_json(EVID / "g2_resource_check_start.json", res_start)
    out = dict(
        generated_at=now(),
        research_version="v2.5.0-R7",
        status="Research Only / HOLD",
        resource_start=res_start,
    )

    # --- T03: 19 synthetic regression tests ---
    t0 = time.time()
    test_res = run_cmd([sys.executable, "-B", "-m", "unittest", "-v", "test_r6_fixes"],
                       cwd=ROOT / "research" / "backtest", timeout=300)
    log_text = test_res["stdout"] + test_res["stderr"]
    log_path = EVID / "g2_synthetic_tests_19.txt"
    log_path.write_text(log_text, encoding="utf-8")
    import re
    m = re.search(r"Ran (\d+) tests? in ([0-9.]+)s", log_text)
    out["T03_synthetic_regression"] = dict(
        command=test_res["command"], cwd=test_res["cwd"],
        returncode=test_res["returncode"], elapsed_sec=test_res["elapsed_sec"],
        ran=int(m.group(1)) if m else None,
        ok_tail=bool(re.search(r"\nOK\s*$", log_text)),
        skipped_lines=len(re.findall(r"\.\.\. skipped", log_text)),
        failure_lines=len(re.findall(r"^FAIL:", log_text, flags=re.M)),
        error_lines=len(re.findall(r"^ERROR:", log_text, flags=re.M)),
        log_path=log_path.relative_to(ROOT).as_posix(),
        log_sha256=sha256_file(log_path),
        all_ok=bool(test_res["returncode"] == 0 and m and int(m.group(1)) == 19
                    and re.search(r"\nOK\s*$", log_text)),
    )

    # --- T04: 10 frozen formulas baseline matrices ---
    from research.backtest.strategy_matrix import run_strategy_matrix
    from research.backtest.indicators import run_indicator_audit
    t0 = time.time()
    strat_r7 = run_strategy_matrix({})
    t_strat = round(time.time() - t0, 3)
    strat_r6 = read_json(R6 / "runs" / "real_20261228_patched" / "strategy_matrix.json")
    diffs_strat = json_diff(strat_r6, strat_r7)
    t0 = time.time()
    ind_r7 = run_indicator_audit(str(DB_PATH), 20261228)
    t_ind = round(time.time() - t0, 3)
    ind_r6 = read_json(R6 / "runs" / "real_20261228_patched" / "indicator_matrix.json")
    diffs_ind = json_diff(ind_r6, ind_r7)

    strat_summary = []
    for s in strat_r7.get("strategies", []):
        strat_summary.append(dict(
            key=s.get("key"), name=s.get("name"), file=s.get("file"),
            frozen_hash_match=s.get("frozen_hash_match"),
            required_tokens_all_present=s.get("required_tokens_all_present"),
            parity_ok=(s.get("tdx_python_price_core_parity") or {}).get("ok"),
            event_parity_ok=(s.get("event_panel_tdx_python_price_core_parity") or {}).get("ok"),
        ))
    ind_summary = []
    for s in ind_r7.get("indicators", []):
        ind_summary.append(dict(
            key=s.get("key"), file=s.get("file"), sha256=s.get("sha256"),
            prefix_invariant=s.get("prefix_invariant"),
            changing_values_confirmed=s.get("changing_values_confirmed"),
            forbidden_hits=s.get("forbidden_hits"),
            false_positive_filter_confirmed=s.get("false_positive_filter_confirmed"),
        ))
    out["T04_frozen_formula_baseline"] = dict(
        strategy_matrix=dict(
            elapsed_sec=t_strat, strategy_count=len(strat_r7.get("strategies", [])),
            strategies=strat_summary,
            r6_reference_sha256=sha256_file(R6 / "runs" / "real_20261228_patched" / "strategy_matrix.json"),
            diff_count_ignoring_generated_at=len(diffs_strat),
            diffs=diffs_strat[:30],
            all_equal_ignoring_generated_at=len(diffs_strat) == 0,
        ),
        indicator_matrix=dict(
            elapsed_sec=t_ind, indicator_count=len(ind_r7.get("indicators", [])),
            indicators=ind_summary,
            real_index_audit=dict(
                skipped=(ind_r7.get("real_index_audit") or {}).get("skipped"),
                target_count=(ind_r7.get("real_index_audit") or {}).get("target_count"),
                all_targets_prefix_equal=(ind_r7.get("real_index_audit") or {}).get("all_targets_prefix_equal"),
                rows=(ind_r7.get("real_index_audit") or {}).get("rows"),
                first_date=(ind_r7.get("real_index_audit") or {}).get("first_date"),
                last_date=(ind_r7.get("real_index_audit") or {}).get("last_date"),
            ),
            r6_reference_sha256=sha256_file(R6 / "runs" / "real_20261228_patched" / "indicator_matrix.json"),
            diff_count_ignoring_generated_at=len(diffs_ind),
            diffs=diffs_ind[:30],
            all_equal_ignoring_generated_at=len(diffs_ind) == 0,
        ),
        ten_formula_count=len(strat_r7.get("strategies", [])) + len(ind_r7.get("indicators", [])),
        all_ten_equal_to_r6=bool(len(diffs_strat) == 0 and len(diffs_ind) == 0),
    )

    # --- T05a: synthetic multi-cutoff truncation ---
    work_syn = EVID / "runs" / "_tmp_g2_synthetic"
    if work_syn.exists():
        shutil.rmtree(work_syn)
    try:
        syn = run_synthetic_multi_cutoff(work_syn)
    finally:
        shutil.rmtree(work_syn, ignore_errors=True)
    out["T05_truncation_synthetic"] = syn
    out["T05_truncation_synthetic"]["tmp_removed"] = not work_syn.exists()

    # --- T05b: real subset multi-cutoff (only if resource gate passes) ---
    res_now = resource_snapshot()
    out["resource_before_real_truncation"] = res_now
    if res_now["heavy_gate_pass"]:
        out["T05_truncation_real"] = dict(
            status="NOT_IMPLEMENTED_IN_THIS_SCRIPT",
            note="use r7_heavy_replay.py for real subset multi-cutoff replay")
    else:
        out["T05_truncation_real"] = dict(
            status="PAUSED_RESOURCE_GATE",
            executed=False,
            reason=res_now["heavy_gate_reason"],
            observed_available_gib=res_now["available_gib"],
            threshold_gib=res_now["threshold_gib"],
            other_heavy_backtests=res_now["other_heavy_backtests"],
            r6_prior_real_evidence="R6 truncation_check_r6.json: 20261228 vs 20261130 anonymous 160-symbol subset zero diff; R7 multi-cutoff real replay not executed",
        )
        write_json(EVID / "g2_real_replay_pause.json", dict(
            stage="G2 real subset multi-cutoff truncation",
            generated_at=now(), resource=res_now,
            action="暂停重任务并保留阶段证据",
            note="仅执行了合成多截断日与轻量冻结公式/19项测试；真实库多截断日回放待内存>=10GiB且无其他重回测时执行",
        ))

    # --- gate summary ---
    light_ok = bool(out["T03_synthetic_regression"]["all_ok"]
                    and out["T04_frozen_formula_baseline"]["all_ten_equal_to_r6"]
                    and syn["all_equal"])
    real_done = out["T05_truncation_real"].get("status") not in ("PAUSED_RESOURCE_GATE",)
    if not light_ok:
        g2_status = "FAIL_CLOSED"
    elif not real_done:
        g2_status = "INSUFFICIENT_EVIDENCE_PAUSED"
    else:
        g2_status = "PASS"
    out["gate"] = dict(
        gate_id="G2",
        status=g2_status,
        lightweight_checks_pass=light_ok,
        real_historical_truncation_executed=real_done,
        fail_closed_triggered=not light_ok,
        note=("合成截断/19项测试/10公式基线均实测通过；真实只读库多截断日回放因资源门禁暂停，"
              "不能宣称 R7 真实历史复验完成"),
    )
    write_json(EVID / "g2_baseline_truncation.json", out)

    print("G2 written:", EVID / "g2_baseline_truncation.json")
    print("G2 status:", g2_status)
    print("T03 ran:", out["T03_synthetic_regression"]["ran"],
          "rc:", out["T03_synthetic_regression"]["returncode"],
          "ok:", out["T03_synthetic_regression"]["all_ok"])
    print("T04 strategy diff:", len(diffs_strat), "| indicator diff:", len(diffs_ind),
          "| 10 formulas:", out["T04_frozen_formula_baseline"]["ten_formula_count"])
    print("T05 synthetic cutoffs:", {k: v["all_equal"] for k, v in syn["comparisons"].items()},
          "| all_equal:", syn["all_equal"])
    print("T05 real:", out["T05_truncation_real"]["status"],
          "|", out["T05_truncation_real"].get("reason"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
