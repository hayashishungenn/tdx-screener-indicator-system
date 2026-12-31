"""R9 before/after bounded sample benchmark (synthetic + small real subset).

Writes evidence/v2.5.0-R9-{before|after}-sample.json; leaves no temp files.
Strict resource checks: available >= 4 GiB and worker RSS <= 4 GiB.
"""
import argparse
import csv
import hashlib
import json
import sqlite3
import sys
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "research" / "backtest"))
sys.path.insert(0, str(ROOT / "scripts"))

import psutil

from r8_common import now, read_json, resource_snapshot, sha256_file, write_json

EVID = ROOT / "evidence"
DB = Path(r"D:\Projects\stockdata\a_share_prices.db")
FIXTURE = ROOT / "research" / "backtest" / "fixtures" / "xg3_20261218" / "20261218_主板日周双向上非ST_50只.csv"
TMP_SYNTH = EVID / "_r9_tmp_synth.db"
TMP_REAL = EVID / "_r9_tmp_real_small.db"
TIMING_KEYS = {"elapsed_scan_sec", "generated_at", "timestamp", "command", "cwd"}


def _key(k):
    if isinstance(k, str):
        return k
    if isinstance(k, (tuple, list)):
        return "|".join(str(x) for x in k)
    return str(k)


def normalize(obj):
    if isinstance(obj, dict):
        return {_key(k): normalize(v) for k, v in obj.items() if _key(k) not in TIMING_KEYS}
    if isinstance(obj, (list, tuple)):
        return [normalize(v) for v in obj]
    if hasattr(obj, "item"):
        try:
            return obj.item()
        except Exception:
            return obj
    return obj


def canon_hash(obj):
    text = json.dumps(normalize(obj), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def mem_stats():
    proc = psutil.Process()
    mi = proc.memory_info()
    vm = psutil.virtual_memory()
    peak_wset = getattr(mi, "peak_wset", None)
    return dict(rss_mb=round(mi.rss / 1024 ** 2, 2),
                peak_wset_mb=round(peak_wset / 1024 ** 2, 2) if peak_wset is not None else None,
                available_gib=round(vm.available / 1024 ** 3, 3),
                used_percent=round(vm.percent, 2))


class GateMonitor:
    def __init__(self, label):
        self.label = label
        self.min_available = None
        self.max_rss_mb = 0.0
        self.max_peak_wset_mb = 0.0
        self.samples = []
        self.aborted = False

    def sample(self, point):
        m = mem_stats()
        self.min_available = m["available_gib"] if self.min_available is None else min(self.min_available, m["available_gib"])
        self.max_rss_mb = max(self.max_rss_mb, m["rss_mb"])
        if m["peak_wset_mb"] is not None:
            self.max_peak_wset_mb = max(self.max_peak_wset_mb, m["peak_wset_mb"])
        self.samples.append(dict(point=point, **m))
        if m["available_gib"] < 4.0 or m["rss_mb"] > 4 * 1024:
            self.aborted = True
            raise RuntimeError(f"resource gate breached at {point}: available={m['available_gib']}GiB rss={m['rss_mb']}MB")

    def summary(self):
        return dict(min_available_gib=self.min_available,
                    max_rss_mb=round(self.max_rss_mb, 2),
                    max_peak_wset_mb=round(self.max_peak_wset_mb, 2),
                    samples=self.samples, aborted=self.aborted)


def build_subset_db(path, symbols, start_date, end_date):
    if path.exists():
        path.unlink()
    src = sqlite3.connect(DB.resolve().as_uri() + "?mode=ro", uri=True)
    src.execute("PRAGMA query_only=ON")
    con = sqlite3.connect(path)
    try:
        for table in ("stocks", "daily_prices", "adjust_events", "share_capital",
                      "financials", "index_daily", "trading_calendar"):
            ddl = src.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                              (table,)).fetchone()[0]
            con.execute(ddl)
        marks = ",".join("?" for _ in symbols)
        for table in ("stocks",):
            cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
            con.executemany(f"INSERT INTO {table} VALUES({','.join('?' * len(cols))})",
                            src.execute(f"SELECT * FROM {table} WHERE symbol IN ({marks})", symbols).fetchall())
        for table in ("daily_prices", "adjust_events"):
            cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
            con.executemany(f"INSERT INTO {table} VALUES({','.join('?' * len(cols))})",
                            src.execute(f"SELECT * FROM {table} WHERE symbol IN ({marks}) AND date BETWEEN ? AND ? ORDER BY symbol,date",
                                        (*symbols, start_date, end_date)).fetchall())
        cols = [r[1] for r in src.execute("PRAGMA table_info(share_capital)")]
        con.executemany(f"INSERT INTO share_capital VALUES({','.join('?' * len(cols))})",
                        src.execute(f"SELECT * FROM share_capital WHERE symbol IN ({marks}) AND date<=?",
                                    (*symbols, end_date)).fetchall())
        cols = [r[1] for r in src.execute("PRAGMA table_info(financials)")]
        con.executemany(f"INSERT INTO financials VALUES({','.join('?' * len(cols))})",
                        src.execute(f"SELECT * FROM financials WHERE symbol IN ({marks}) AND report_date<=? AND avail_date<=? ORDER BY symbol,report_date",
                                    (*symbols, end_date, end_date)).fetchall())
        cols = [r[1] for r in src.execute("PRAGMA table_info(index_daily)")]
        con.executemany(f"INSERT INTO index_daily VALUES({','.join('?' * len(cols))})",
                        src.execute("SELECT * FROM index_daily WHERE symbol='sh000300' AND date BETWEEN ? AND ? ORDER BY date",
                                    (start_date, end_date)).fetchall())
        cols = [r[1] for r in src.execute("PRAGMA table_info(trading_calendar)")]
        con.executemany(f"INSERT INTO trading_calendar VALUES({','.join('?' * len(cols))})",
                        src.execute("SELECT * FROM trading_calendar WHERE date BETWEEN ? AND ? ORDER BY date",
                                    (start_date, end_date)).fetchall())
        con.commit()
    finally:
        con.close()
        src.close()


def component_result(obj, sample_n=3):
    norm = normalize(obj)
    if isinstance(norm, list):
        return dict(count=len(norm), sha256=canon_hash(norm),
                    sample=norm[:sample_n])
    if isinstance(norm, dict):
        return dict(keys=len(norm), sha256=canon_hash(norm),
                    sample={k: norm[k] for k in list(norm)[:sample_n]})
    return dict(sha256=canon_hash(norm), sample=norm)


def run_one(db_path, cfg, monitor, label, collect_trades=False):
    from research.backtest.runner import scan_all, evaluate_all, limit_policy_sensitivity
    from research.backtest.walkforward import evaluate_walk_forward, annual_performance
    from research.backtest.portfolio import run_portfolio
    from research.backtest.walkforward import filter_window_signals
    t0 = time.time()
    monitor.sample(f"{label}:before_scan")
    scan = scan_all(db_path, cfg, sample_symbols=set(), progress=False)
    monitor.sample(f"{label}:after_scan")
    res = dict(
        signals=component_result(scan["signals"]),
        signals_sorted=component_result(sorted(scan["signals"],
                                               key=lambda r: (r["variant_key"], int(r["signal_date"]), r["symbol"]))),
        stock_map_len=len(scan["stock_map"]),
        stock_map_keys=component_result(sorted(str(k) for k in scan["stock_map"].keys())),
        coverage=component_result(scan["coverage"]),
        filter_funnel_raw=component_result(scan.get("filter_funnel_raw", {})),
    )
    rows, cap_rows, eval_sec = evaluate_all(scan, cfg, progress=False)
    monitor.sample(f"{label}:after_evaluate_all")
    res["evaluate_rows"] = component_result(rows)
    res["capacity_rows"] = component_result(cap_rows)
    res["funnel_rows"] = component_result(scan.get("funnel_rows", []))
    res["funnel_summary"] = component_result(scan.get("funnel_summary", {}))
    wf_rows, wf_folds = evaluate_walk_forward(scan, cfg, progress=False)
    monitor.sample(f"{label}:after_walk_forward")
    res["walk_forward_rows"] = component_result(wf_rows)
    res["walk_forward_folds"] = component_result(wf_folds)
    annual = annual_performance(scan, cfg, progress=False)
    monitor.sample(f"{label}:after_annual")
    res["annual_rows"] = component_result(annual)
    lim_rows, lim_note = limit_policy_sensitivity(scan, cfg, progress=False)
    monitor.sample(f"{label}:after_limit_policy")
    res["limit_policy_rows"] = component_result(lim_rows)
    res["limit_policy_note"] = lim_note
    if collect_trades:
        # direct portfolio trades/nav equivalence for variants present in signals
        tr = {}
        windows = cfg.get("windows") or {}
        wname = next(iter(windows))
        wstart, wend = windows[wname]
        cost = cfg["cost_scenarios"].get("baseline", next(iter(cfg["cost_scenarios"].values())))
        for vkey in sorted({r["variant_key"] for r in scan["signals"]}):
            recs = [r for r in scan["signals"] if r["variant_key"] == vkey]
            filtered, _ = filter_window_signals(
                recs, wname, wstart, wend, scan["calendar"], int(cfg["holding_days"]),
                cfg["purge_days"], cfg["embargo_days"], max_defer_days=int(cfg.get("max_defer_days", 0)))
            if not filtered:
                continue
            trades, nav = run_portfolio(
                filtered, scan["stock_map"], scan["calendar"], wstart, wend, cost,
                capacity=int(cfg["default_capacity"]), holding_days=int(cfg["holding_days"]),
                limit_policy_mode=str(cfg.get("limit_policy", "optimistic")))
            tr[vkey] = dict(trades=component_result(trades), nav=component_result(nav))
            monitor.sample(f"{label}:after_trades_{vkey}")
        res["direct_trades_nav"] = tr
    res["elapsed_sec"] = round(time.time() - t0, 3)
    res["scan_coverage"] = scan["coverage"]
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["before", "after"], required=True)
    args = ap.parse_args()
    monitor = GateMonitor(args.stage)
    monitor.sample("start")
    source_st0 = DB.stat()
    out = dict(generated_at=now(), research_version="v2.5.0-R9", stage=args.stage,
               status="HOLD / Research Only",
               source_db_stat_before=dict(bytes=source_st0.st_size, mtime_epoch=source_st0.st_mtime),
               worker_pid=psutil.Process().pid)
    tracemalloc.start()
    try:
        # ---------- synthetic sample ----------
        from test_r1_cli import build_db, make_config
        build_db(TMP_SYNTH, 20261231, 20260615)
        cfg_s = make_config(20261231)
        cfg_s["windows"] = {"full_2016_2026": [20260101, 20261231],
                            "train_2016_2020": [20260101, 20260630],
                            "valid_2021_2023": [20260701, 20260930],
                            "test_2024_2026": [20261001, 20261231]}
        cfg_s["walk_forward"] = {"enabled": True, "modes": ["rolling"],
                                 "train_days": 120, "valid_days": 30, "test_days": 30,
                                 "step_days": 30, "max_folds_per_mode": None,
                                 "variants": ["XG1_legacy", "XG2_legacy", "XG4_legacy",
                                              "XG1_price_only_all", "XG2_price_only_only"],
                                 "cost_scenario": "gross", "capacity": 2}
        cfg_s["walk_forward"]["variants"] = ["XG1_legacy", "XG2_legacy", "XG4_legacy",
                                             "XG1_price_only_all", "XG2_price_only_all",
                                             "XG4_price_only_all"]
        out["synthetic"] = run_one(TMP_SYNTH, cfg_s, monitor, "synthetic", collect_trades=True)
        monitor.sample("synthetic:done")

        # ---------- real small subset (12 anonymous symbols, 2022-2026) ----------
        with open(FIXTURE, encoding="utf-8") as fh:
            sample_symbols = [r["symbol"] for r in csv.DictReader(fh)][:12]
        build_subset_db(TMP_REAL, sample_symbols, 20210101, 20261228)
        cfg_r = dict(
            research_version="v2.5.0-R9-sample",
            asof=20261228, start_date=20220101, lookback_start=20210101,
            holding_days=5, xg3_holding_days=3, purge_days=5, embargo_days=5,
            max_defer_days=2, default_capacity=2, capacities=[2],
            run_xg3_fixed=False, run_indicator_audit=False,
            windows={"full_2022_2026": [20220101, 20261228],
                     "train_2022_2024": [20220101, 20241231],
                     "valid_2025": [20250101, 20251231],
                     "test_2026": [20260101, 20261228]},
            cost_scenarios={
                "gross": {"label": "gross", "roundtrip_fee_pct": 0.0, "buy_fee_pct": 0.0,
                          "sell_fee_pct": 0.0, "slippage_one_way_bps": 0.0},
                "baseline": {"label": "baseline", "use_fee_rule_table": True,
                             "buy_commission_pct": 0.05, "sell_commission_pct": 0.05,
                             "slippage_one_way_bps": 10.0},
            },
            bootstrap={"resamples": 30, "block_length": 5, "seed": 20261229},
            walk_forward={"enabled": True, "modes": ["rolling"],
                          "train_days": 120, "valid_days": 30, "test_days": 30,
                          "step_days": 30, "max_folds_per_mode": None,
                          "variants": ["XG1_legacy", "XG2_legacy", "XG4_legacy",
                                       "XG1_price_only_all", "XG2_price_only_all",
                                       "XG4_price_only_all"],
                          "cost_scenario": "baseline", "capacity": 2},
            delisting_recovery_rate=1.0,
            limit_policy="optimistic", fee_rule_policy="historical_table_v1",
            risk_free_rate=0.0, annualization=252,
        )
        out["real_small"] = run_one(TMP_REAL, cfg_r, monitor, "real_small", collect_trades=True)
        monitor.sample("real_small:done")
        out["sample_symbols_count"] = len(sample_symbols)
    finally:
        _, peak_traced = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        for p in (TMP_SYNTH, TMP_REAL):
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
    source_st1 = DB.stat()
    out["tracemalloc_peak_mb"] = round(peak_traced / 1024 ** 2, 3)
    out["resource_gate"] = monitor.summary()
    out["gate_passed"] = bool(not monitor.aborted
                              and out["resource_gate"]["min_available_gib"] >= 4.0
                              and out["resource_gate"]["max_rss_mb"] <= 4 * 1024)
    out["source_db_stat_after"] = dict(bytes=source_st1.st_size, mtime_epoch=source_st1.st_mtime,
                                       unchanged=(source_st1.st_size == source_st0.st_size
                                                  and abs(source_st1.st_mtime - source_st0.st_mtime) < 1e-6))
    out["temp_files_removed"] = not TMP_SYNTH.exists() and not TMP_REAL.exists()
    out["status"] = "OK" if out["gate_passed"] and out["temp_files_removed"] else "STOPPED"
    write_json(EVID / f"v2.5.0-R9-{args.stage}-sample.json", out)
    print(f"R9 {args.stage} sample written; synthetic signals={out['synthetic']['signals']['count']}, "
          f"real signals={out['real_small']['signals']['count']}, "
          f"max_rss_mb={out['resource_gate']['max_rss_mb']}, min_avail={out['resource_gate']['min_available_gib']}, "
          f"tracemalloc_peak_mb={out['tracemalloc_peak_mb']}, gate={out['gate_passed']}")
    return 0 if out["status"] == "OK" else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        stage = "unknown"
        if "--stage" in sys.argv:
            i = sys.argv.index("--stage")
            if i + 1 < len(sys.argv):
                stage = sys.argv[i + 1]
        vm = psutil.virtual_memory()
        proc = psutil.Process().memory_info()
        write_json(EVID / f"v2.5.0-R9-{stage}-sample-breakpoint.json", dict(
            generated_at=now(), research_version="v2.5.0-R9", stage=stage,
            status="STOPPED_RESOURCE_GATE",
            error=f"{type(exc).__name__}: {exc}",
            observed_available_gib=round(vm.available / 1024 ** 3, 3),
            observed_rss_mb=round(proc.rss / 1024 ** 2, 2),
            temp_files_removed=not TMP_SYNTH.exists() and not TMP_REAL.exists(),
            note="按R9资源门禁中止当前测试；未强行继续，未伪造结果"))
        print(f"STOPPED_SAFE stage={stage}: {type(exc).__name__}: {exc}; "
              f"available={round(vm.available/1024**3,3)}GiB")
        raise SystemExit(2)
