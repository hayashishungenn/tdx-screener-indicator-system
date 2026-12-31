"""R7 optional heavy replay: full real baseline reproduction and real multi-cutoff truncation.

Refuses to run unless the resource gate passes: available RAM >= 10 GiB and no
other heavy backtest process active.  All temporary files stay inside the R7
evidence directory and are removed after the check.
"""
import csv
import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from r7_common import (DB_PATH, EVID, R6, ROOT, now, read_json, resource_snapshot,
                       run_cmd, sha256_file, write_json)

CLI = ROOT / "research_cli.py"
REAL_CUTOFFS = [20241231, 20251231, 20261130]
FULL_ASOF = 20261228
SUB_START = 20240101
LOOKBACK_START = 20230101
SYMBOL_LIMIT = 120


def build_subset_db(path, symbols, max_asof):
    if path.exists():
        path.unlink()
    src = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
    src.execute("PRAGMA query_only=ON")
    con = sqlite3.connect(path)
    for table in ("stocks", "daily_prices", "adjust_events", "share_capital",
                  "financials", "index_daily", "trading_calendar"):
        ddl = src.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                          (table,)).fetchone()[0]
        con.execute(ddl)
    marks = ",".join("?" for _ in symbols)
    n_stocks = len(src.execute("PRAGMA table_info(stocks)").fetchall())
    con.executemany("INSERT INTO stocks VALUES(" + ",".join("?" * n_stocks) + ")",
                    src.execute(f"SELECT * FROM stocks WHERE symbol IN ({marks})", symbols).fetchall())
    n_dp = len(src.execute("PRAGMA table_info(daily_prices)").fetchall())
    con.executemany("INSERT INTO daily_prices VALUES(" + ",".join("?" * n_dp) + ")",
                    src.execute(f"SELECT * FROM daily_prices WHERE symbol IN ({marks}) AND date BETWEEN 20221001 AND ? ORDER BY symbol,date",
                                (*symbols, max_asof)).fetchall())
    n_ae = len(src.execute("PRAGMA table_info(adjust_events)").fetchall())
    con.executemany("INSERT INTO adjust_events VALUES(" + ",".join("?" * n_ae) + ")",
                    src.execute(f"SELECT * FROM adjust_events WHERE symbol IN ({marks}) AND date BETWEEN 20221001 AND ? ORDER BY symbol,date,seq",
                                (*symbols, max_asof)).fetchall())
    con.executemany("INSERT INTO share_capital VALUES(?,?,?,?,?)",
                    src.execute(f"SELECT symbol,date,float_a_shares,total_shares,source FROM share_capital WHERE symbol IN ({marks}) AND date<=?",
                                (*symbols, max_asof)).fetchall())
    nfin = len(src.execute("PRAGMA table_info(financials)").fetchall())
    con.executemany("INSERT INTO financials VALUES(" + ",".join("?" * nfin) + ")",
                    src.execute(f"SELECT * FROM financials WHERE symbol IN ({marks}) AND report_date<=? AND avail_date<=? ORDER BY symbol,report_date",
                                (*symbols, max_asof, max_asof)).fetchall())
    n_idx = len(src.execute("PRAGMA table_info(index_daily)").fetchall())
    con.executemany("INSERT INTO index_daily VALUES(" + ",".join("?" * n_idx) + ")",
                    src.execute("SELECT * FROM index_daily WHERE symbol='sh000300' AND date BETWEEN 20221001 AND ? ORDER BY date",
                                (max_asof,)).fetchall())
    n_cal = len(src.execute("PRAGMA table_info(trading_calendar)").fetchall())
    con.executemany("INSERT INTO trading_calendar VALUES(" + ",".join("?" * n_cal) + ")",
                    src.execute("SELECT * FROM trading_calendar WHERE date BETWEEN 20221001 AND ? ORDER BY date",
                                (max_asof,)).fetchall())
    con.commit()
    con.close()
    src.close()


def make_cfg(asof):
    return {
        "research_version": "v2.5.0-R7-replay",
        "asof": asof,
        "start_date": SUB_START,
        "lookback_start": LOOKBACK_START,
        "holding_days": 5,
        "xg3_holding_days": 3,
        "purge_days": 5,
        "embargo_days": 5,
        "max_defer_days": 2,
        "default_capacity": 2,
        "capacities": [2],
        "run_xg3_fixed": False,
        "run_indicator_audit": False,
        "walk_forward": {"enabled": False},
        "windows": {"full_2016_2026": [SUB_START, asof]},
        "cost_scenarios": {
            "gross": {"label": "gross", "roundtrip_fee_pct": 0.0, "buy_fee_pct": 0.0,
                      "sell_fee_pct": 0.0, "slippage_one_way_bps": 0.0},
            "baseline": {"label": "baseline", "use_fee_rule_table": True,
                         "buy_commission_pct": 0.05, "sell_commission_pct": 0.05,
                         "slippage_one_way_bps": 10.0},
        },
        "bootstrap": {"resamples": 30, "block_length": "ppw_optimal", "seed": 20261229,
                      "method": "stationary", "batch_method": "iid_signal_day"},
    }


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


def run_real_truncation(work):
    src = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
    src.execute("PRAGMA query_only=ON")
    rows = src.execute("""
        SELECT p.symbol FROM daily_prices p JOIN stocks s ON s.symbol=p.symbol
        WHERE p.date=? AND s.active_status='active'
          AND s.board IN ('SH_MAIN','SZ_MAIN') AND p.volume_shares>0
        ORDER BY p.amount_yuan DESC LIMIT ?""", (FULL_ASOF, SYMBOL_LIMIT)).fetchall()
    src.close()
    symbols = [r[0] for r in rows]
    runs = {}
    for label, max_asof in [("full", FULL_ASOF)] + [(f"cut_{c}", c) for c in REAL_CUTOFFS]:
        dbp = work / f"real_{label}.db"
        build_subset_db(dbp, symbols, max_asof)
        cfgp = work / f"cfg_{label}.json"
        cfgp.write_text(json.dumps(make_cfg(max_asof), ensure_ascii=False, indent=2),
                        encoding="utf-8")
        out = work / f"out_{label}"
        trace = work / f"trace_{label}.json"
        res = run_cmd([sys.executable, "-B", str(CLI), "--db", str(dbp),
                       "--config", str(cfgp), "--out", str(out), "--skip-xg3",
                       "--trace-out", str(trace)], cwd=ROOT, timeout=1800)
        runs[label] = dict(returncode=res["returncode"], elapsed_sec=res["elapsed_sec"],
                           stderr_tail=res["stderr"][-500:],
                           trace_bytes=trace.stat().st_size if trace.exists() else 0)
    full = json.loads((work / "trace_full.json").read_text(encoding="utf-8"))
    comparisons = {}
    for c in REAL_CUTOFFS:
        trunc = json.loads((work / f"trace_cut_{c}.json").read_text(encoding="utf-8"))
        comparisons[str(c)] = compare_traces(full, trunc, c)
    all_ok = (len(symbols) >= 100 and all(v["returncode"] == 0 for v in runs.values())
              and all(x["all_equal"] for x in comparisons.values()))
    return dict(label="实测", anonymous_symbol_count=len(symbols),
                full_asof=FULL_ASOF, cutoffs=REAL_CUTOFFS, date_range="2022-10-01..20261228 subset",
                runs=runs, comparisons=comparisons, all_ok=bool(all_ok))


def run_full_baseline_replay():
    out_dir = EVID / "runs" / "baseline_real_20261229"
    if out_dir.exists() and any(out_dir.iterdir()):
        return dict(status="SKIPPED_OUTPUT_EXISTS_NONEMPTY", out_dir=str(out_dir))
    res = run_cmd([sys.executable, "-B", str(CLI), "--db", str(DB_PATH),
                   "--asof", str(FULL_ASOF),
                   "--config", str(R6 / "config_r6_20261228.json"),
                   "--out", str(out_dir),
                   "--freeze-manifest", str(R6 / "freeze_manifest_r6_patched.json")],
                  cwd=ROOT, timeout=3600)
    ref_man = read_json(R6 / "runs" / "real_20261228_patched" / "manifest_sha256.json")
    comparison = []
    same = 0
    for item in ref_man["deliverables"]:
        p = out_dir / item["rel"]
        actual = sha256_file(p) if p.exists() else None
        ok = actual == item["sha256"]
        same += int(ok)
        comparison.append(dict(rel=item["rel"], expected=item["sha256"], actual=actual,
                               match=ok, expected_bytes=item["bytes"],
                               actual_bytes=p.stat().st_size if p.exists() else None))
    return dict(status="OK" if res["returncode"] == 0 else "FAILED",
                returncode=res["returncode"], elapsed_sec=res["elapsed_sec"],
                stderr_tail=res["stderr"][-1000:], out_dir=str(out_dir),
                deliverables_total=len(comparison), exact_hash_match=same,
                comparison=comparison)


def main():
    res = resource_snapshot()
    status_path = EVID / "heavy_replay_status.json"
    if not res["heavy_gate_pass"]:
        payload = dict(generated_at=now(), executed=False, status="PAUSED_RESOURCE_GATE",
                       resource=res,
                       action="暂停重任务并保留阶段证据；内存需>=10GiB且无其他重回测",
                       note="未执行真实多截断日回放与完整真实基线重放")
        write_json(status_path, payload)
        write_json(EVID / "g2_real_replay_pause.json", payload)
        print("PAUSED_RESOURCE_GATE:", res["heavy_gate_reason"])
        return 0
    work = EVID / "runs" / "_tmp_r7_real_trunc"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)
    try:
        trunc = run_real_truncation(work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    trunc["tmp_removed"] = not work.exists()
    write_json(EVID / "g2_real_truncation.json", dict(generated_at=now(), **trunc))
    full_replay = run_full_baseline_replay()
    write_json(EVID / "g2_full_baseline_replay.json", dict(generated_at=now(), **full_replay))
    payload = dict(generated_at=now(), executed=True, status="OK",
                   resource=res, truncation=trunc, full_replay=full_replay)
    write_json(status_path, payload)
    print("heavy replay done; trunc all_ok:", trunc["all_ok"],
          "full exact matches:", full_replay.get("exact_hash_match"), "/", full_replay.get("deliverables_total"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
