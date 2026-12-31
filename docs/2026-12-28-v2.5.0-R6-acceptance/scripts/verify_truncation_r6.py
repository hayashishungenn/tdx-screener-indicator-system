"""R6 prefix-truncation invariance on an anonymous real-data subset.

Full asof 20261228 vs physically truncated 20261130, >=100 anonymous symbols.
Temporary subset DBs and trace files live only inside
docs/.../runs/_tmp_truncation and are removed after the check; only aggregate
counts/hashes are retained.
"""
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ACCEPT = Path(__file__).resolve().parents[1]
DB = Path(r"D:\Projects\stockdata\a_share_prices.db")
WORK = ACCEPT / "runs" / "_tmp_truncation"
CLI = ROOT / "research_cli.py"


def build_subset_db(path, symbols, max_asof):
    if path.exists():
        path.unlink()
    src = sqlite3.connect(DB.resolve().as_uri() + "?mode=ro", uri=True)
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
        "research_version": "v2.5.0-R6",
        "asof": asof,
        "start_date": 20240101,
        "lookback_start": 20230101,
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
        "windows": {"full_2016_2026": [20240101, asof]},
        "cost_scenarios": {
            "gross": {"label": "gross", "roundtrip_fee_pct": 0.0, "buy_fee_pct": 0.0,
                      "sell_fee_pct": 0.0, "slippage_one_way_bps": 0.0},
            "baseline": {"label": "baseline", "use_fee_rule_table": True,
                         "buy_commission_pct": 0.05, "sell_commission_pct": 0.05,
                         "slippage_one_way_bps": 10.0},
        },
        "bootstrap": {"resamples": 30, "block_length": "ppw_optimal", "seed": 20261227,
                      "method": "stationary", "batch_method": "iid_signal_day"},
    }


def run_cli(db, cfg_path, out, trace):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    cmd = [sys.executable, "-B", str(CLI), "--db", str(db), "--config", str(cfg_path),
           "--out", str(out), "--skip-xg3", "--trace-out", str(trace)]
    t0 = time.time()
    p = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return p, round(time.time() - t0, 2)


def compare(full, trunc, cut):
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


def run_synthetic(work):
    """Synthetic full-vs-cut prefix trace comparison (no real data)."""
    sys.path.insert(0, str(ROOT / "research" / "backtest"))
    sys.path.insert(0, str(ROOT))
    from test_r1_cli import build_db, make_config
    swork = work / "synthetic"
    swork.mkdir(parents=True, exist_ok=True)
    full_asof, cut = 20261231, 20261230
    full_db = swork / "full.db"
    build_db(full_db, full_asof, 20261229)
    cut_db = swork / "cut.db"
    src = sqlite3.connect(full_db)
    con = sqlite3.connect(cut_db)
    for table in ("trading_calendar", "daily_prices", "adjust_events", "stocks",
                  "share_capital", "financials", "index_daily"):
        cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
        ddl = src.execute("SELECT sql FROM sqlite_master WHERE name=?", (table,)).fetchone()[0]
        con.execute(ddl)
        if "date" in cols:
            rows = src.execute(f"SELECT * FROM {table} WHERE date<=?", (cut,)).fetchall()
        else:
            rows = src.execute(f"SELECT * FROM {table}").fetchall()
        con.executemany(f"INSERT INTO {table} VALUES({','.join('?' * len(cols))})", rows)
    src.close()
    con.commit()
    con.close()
    results = {}
    for label, dbp, asof in (("full", full_db, full_asof), ("cut", cut_db, cut)):
        cfg = make_config(asof)
        cfg["max_defer_days"] = 2
        cfg["walk_forward"] = {"enabled": False}
        cfg["run_indicator_audit"] = False
        cfgp = swork / f"cfg_{label}.json"
        cfgp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        out = swork / f"out_{label}"
        trace = swork / f"trace_{label}.json"
        p, sec = run_cli(dbp, cfgp, out, trace)
        results[label] = dict(returncode=p.returncode, elapsed_sec=sec,
                              trace_bytes=trace.stat().st_size if trace.exists() else 0)
    full = json.loads((swork / "trace_full.json").read_text(encoding="utf-8"))
    trunc = json.loads((swork / "trace_cut.json").read_text(encoding="utf-8"))
    cmp = compare(full, trunc, cut)
    return dict(full_asof=full_asof, cut_asof=cut, runs=results, comparison=cmp,
                all_equal=bool(cmp["all_equal"] and all(v["returncode"] == 0
                                                         for v in results.values())))


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True, exist_ok=True)
    st_before = DB.stat()
    src = sqlite3.connect(DB.resolve().as_uri() + "?mode=ro", uri=True)
    src.execute("PRAGMA query_only=ON")
    rows = src.execute("""
        SELECT p.symbol FROM daily_prices p JOIN stocks s ON s.symbol=p.symbol
        WHERE p.date=20261228 AND s.active_status='active'
          AND s.board IN ('SH_MAIN','SZ_MAIN') AND p.volume_shares>0
        ORDER BY p.amount_yuan DESC LIMIT 160
    """).fetchall()
    src.close()
    symbols = [r[0] for r in rows]
    full_asof, cut = 20261228, 20261130
    results = {}
    for label, max_asof in (("full", full_asof), ("cut", cut)):
        dbp = WORK / f"subset_{label}.db"
        build_subset_db(dbp, symbols, max_asof)
        cfgp = WORK / f"cfg_{label}.json"
        cfgp.write_text(json.dumps(make_cfg(max_asof), ensure_ascii=False, indent=2), encoding="utf-8")
        out = WORK / f"out_{label}"
        trace = WORK / f"trace_{label}.json"
        p, sec = run_cli(dbp, cfgp, out, trace)
        results[label] = dict(returncode=p.returncode, elapsed_sec=sec,
                              stderr_tail=p.stderr[-800:],
                              trace_bytes=trace.stat().st_size if trace.exists() else 0)
        if p.returncode != 0:
            print("CLI failed", label, p.stderr[-2000:])
            return 1
    full = json.loads((WORK / "trace_full.json").read_text(encoding="utf-8"))
    trunc = json.loads((WORK / "trace_cut.json").read_text(encoding="utf-8"))
    cmp = compare(full, trunc, cut)
    synthetic = run_synthetic(WORK)
    st_after = DB.stat()
    db_unchanged = (st_before.st_size == st_after.st_size
                    and abs(st_before.st_mtime - st_after.st_mtime) < 1e-6)
    # Clean up temporary DB/traces: a real-data copy must not remain.
    shutil.rmtree(WORK, ignore_errors=True)
    out = dict(
        generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        test_id="T-CUT-real-subset+synthetic",
        anonymous_symbol_count=len(symbols),
        date_range="2022-10-01..20261228 copied subset (real DB read-only)",
        full_asof=full_asof, cut_asof=cut,
        runs=results, comparison=cmp,
        synthetic=synthetic,
        source_db_unchanged_stat=db_unchanged,
        tmp_removed=not WORK.exists(),
        synthetic_counterpart="T-CUT synthetic full-vs-cut CLI trace above + test_r5_fixes/test_r1_cli logs",
        all_ok=bool(cmp["all_equal"] and synthetic["all_equal"] and len(symbols) >= 100
                    and all(v["returncode"] == 0 for v in results.values())
                    and db_unchanged),
    )
    (ACCEPT / "truncation_check_r6.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
