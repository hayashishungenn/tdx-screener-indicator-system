"""R8 continuation: real read-only DB 500/1000-day strategy walk-forward with resource monitor.

Parent process checks resource gate before start and during worker execution; if
available memory falls below 10 GiB (or another heavy research process appears),
it terminates the worker safely and records PAUSED without writing partial results.
Worker uses existing R7 research modules read-only; no strategy code copied.
"""
import argparse
import copy
import csv
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
CONT = ROOT / "evidence" / "v2.5.0-R8-resume-20261229"
R6_CONFIG = ROOT / "docs" / "2026-12-28-v2.5.0-R6-acceptance" / "config_r6_20261228.json"
DB_PATH = Path(r"D:\Projects\stockdata\a_share_prices.db")
THRESHOLD_GIB = 10.0
POLL_SEC = 5.0
SCHEMES = {
    "wf500": dict(train_days=500, valid_days=120, test_days=120, step_days=120),
    "wf1000": dict(train_days=1000, valid_days=120, test_days=120, step_days=120),
}
SUMMARY_FIELDS = [
    "fold_id", "fold_index", "train_start_rolling", "train_end_rolling",
    "train_rows_rolling", "train_start_expanding", "train_end_expanding",
    "train_rows_expanding", "valid_start", "valid_end", "valid_rows",
    "test_start", "test_end", "test_rows", "test_days_planned",
    "partial_final_fold", "purge_horizon_days", "purge_gap", "variant_key",
    "strategy", "scope", "evaluated", "signals", "filled", "completed_trades",
    "net_mean_pct", "net_median_pct", "nav_total_return_pct", "nav_cagr_pct",
    "nav_maxdd_pct", "sharpe", "cost_total_yuan_sum", "delisting_forced_exits",
    "deferrals", "avg_defer_days", "defer_suspension", "defer_limit_down",
    "test_signal_rows_raw", "test_signal_rows_evaluated", "test_purged_tail_signals",
    "purge_after_sim_dropped", "actual_exit_horizon_max", "insufficient_sample",
    "evidence_state", "qualification_state", "claim_status",
]


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str) + "\n",
                    encoding="utf-8")


def snapshot():
    import psutil
    vm = psutil.virtual_memory()
    return dict(captured_at=now(), available_gib=round(vm.available / (1024 ** 3), 3),
                total_gib=round(vm.total / (1024 ** 3), 3), used_percent=round(vm.percent, 2))


def other_heavy(exclude_pids):
    import psutil
    me = os.getpid()
    out = []
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            info = p.info
            if info.get("pid") in exclude_pids or info.get("pid") == me:
                continue
            if "python" not in (info.get("name") or "").lower():
                continue
            cmd = " ".join(str(x) for x in (info.get("cmdline") or []))
            low = cmd.lower()
            if any(k in low for k in ("research_cli.py", "sector-rotation", "r8_cont_walkforward.py --worker",
                                      "walk_forward")):
                out.append(dict(pid=info.get("pid"), cmdline=cmd[:200]))
        except Exception:
            continue
    return out


def fnum(v):
    if v in (None, ""):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def write_csv(path, rows, fields):
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows([{k: r.get(k) for k in fields} for r in rows])


def worker_main(out_dir):
    out_dir = Path(out_dir)
    import psutil
    start_snap = snapshot()
    if start_snap["available_gib"] < THRESHOLD_GIB:
        return 3
    sys.path.insert(0, str(ROOT))
    from research.backtest.config import load_config
    from research.backtest.runner import scan_all
    from research.backtest.walkforward import evaluate_walk_forward

    base_cfg = load_config(R6_CONFIG)
    variants = list(base_cfg["walk_forward"]["variants"])
    db_st0 = DB_PATH.stat()
    print(f"[worker] start {now()} available={start_snap['available_gib']}GiB", flush=True)
    cfg_scan = copy.deepcopy(base_cfg)
    cfg_scan["run_xg3_fixed"] = False
    cfg_scan["run_indicator_audit"] = False
    t_scan0 = time.time()
    scan = scan_all(DB_PATH, cfg_scan, sample_symbols=set(), progress=True)
    scan_sec = round(time.time() - t_scan0, 2)
    print(f"[worker] scan done {now()} elapsed={scan_sec}s signals={len(scan.get('signals', []))}", flush=True)

    scheme_results = {}
    for name, params in SCHEMES.items():
        cfg = copy.deepcopy(base_cfg)
        cfg["walk_forward"].update(params)
        cfg["walk_forward"]["modes"] = ["rolling"]
        cfg["walk_forward"]["max_folds_per_mode"] = None
        t0 = time.time()
        rows, fold_rows = evaluate_walk_forward(scan, cfg, progress=False)
        setup_sec = round(time.time() - t0, 2)
        for r in rows:
            r["evidence_state"] = "真实"
            r["qualification_state"] = "未知"
            r["claim_status"] = "FAIL_CLOSED_EVIDENCE_GAP_BLOCKED"
        write_csv(out_dir / f"walkforward_{name}_folds.csv", fold_rows,
                  list(fold_rows[0].keys()) if fold_rows else [])
        write_csv(out_dir / f"walkforward_{name}_summary.csv", rows, SUMMARY_FIELDS)
        # variant summaries
        by_variant = {}
        for r in rows:
            v = r["variant_key"]
            it = by_variant.setdefault(v, dict(rows=0, evaluated=0, insufficient=0,
                                               completed=0, nav=[], net=[], raw=0,
                                               evaluated_signals=0, purged_tail=0,
                                               deferrals=0, defer_susp=0, defer_ld=0,
                                               purge_after=0, max_exit=None))
            it["rows"] += 1
            it["raw"] += int(float(r.get("test_signal_rows_raw") or 0))
            it["evaluated_signals"] += int(float(r.get("test_signal_rows_evaluated") or 0))
            it["purged_tail"] += int(float(r.get("test_purged_tail_signals") or 0))
            if str(r.get("evaluated")).lower() == "true":
                it["evaluated"] += 1
                it["completed"] += int(float(r.get("completed_trades") or 0))
                it["deferrals"] += int(float(r.get("deferrals") or 0))
                it["defer_susp"] += int(float(r.get("defer_suspension") or 0))
                it["defer_ld"] += int(float(r.get("defer_limit_down") or 0))
                it["purge_after"] += int(float(r.get("purge_after_sim_dropped") or 0))
                for key, arr in (("nav_total_return_pct", it["nav"]), ("net_mean_pct", it["net"])):
                    val = fnum(r.get(key))
                    if val is not None:
                        arr.append(val)
                h = fnum(r.get("actual_exit_horizon_max"))
                if h is not None:
                    it["max_exit"] = h if it["max_exit"] is None else max(it["max_exit"], h)
            if r.get("insufficient_sample"):
                it["insufficient"] += 1
        variant_summary = {}
        for v, it in sorted(by_variant.items()):
            def med(arr):
                return round(sorted(arr)[len(arr) // 2], 4) if arr else None
            variant_summary[v] = dict(
                rows=it["rows"], evaluated_folds=it["evaluated"],
                insufficient_sample_rows=it["insufficient"],
                completed_trades_sum=it["completed"],
                nav_total_return_pct_median=med(it["nav"]),
                nav_total_return_pct_min=round(min(it["nav"]), 4) if it["nav"] else None,
                nav_total_return_pct_max=round(max(it["nav"]), 4) if it["nav"] else None,
                net_mean_pct_median=med(it["net"]),
                test_signals_raw=it["raw"], test_signals_evaluated=it["evaluated_signals"],
                test_purged_tail=it["purged_tail"],
                signal_coverage_pct=(round(100.0 * it["evaluated_signals"] / it["raw"], 2)
                                     if it["raw"] else None),
                deferrals_sum=it["deferrals"], defer_suspension_sum=it["defer_susp"],
                defer_limit_down_sum=it["defer_ld"],
                purge_after_sim_dropped_sum=it["purge_after"],
                actual_exit_horizon_max=it["max_exit"],
                evidence_state="真实", qualification_state="未知",
                claim_status="FAIL_CLOSED_EVIDENCE_GAP_BLOCKED",
            )
        # boundary checks
        checks = dict(
            fold_count=len(fold_rows),
            test_windows_non_overlapping=all(
                fold_rows[i]["test_end"] < fold_rows[i + 1]["test_start"]
                for i in range(len(fold_rows) - 1)),
            purge_gap_ge_horizon=all(
                int(f["purge_gap_1"]) >= int(f["purge_horizon_days"])
                and int(f["purge_gap_2"]) >= int(f["purge_horizon_days"]) for f in fold_rows),
            train_before_valid=all(int(f["train_end"]) < int(f["valid_start"]) for f in fold_rows),
            valid_before_test=all(int(f["valid_end"]) < int(f["test_start"]) for f in fold_rows),
            raw_equals_evaluated_plus_purged_tail=all(
                int(float(r.get("test_signal_rows_raw") or 0))
                == int(float(r.get("test_signal_rows_evaluated") or 0))
                + int(float(r.get("test_purged_tail_signals") or 0)) for r in rows),
            max_actual_exit_horizon_le_40=(
                all((fnum(r.get("actual_exit_horizon_max")) or 0) <= 40 for r in rows)),
        )
        scheme_results[name] = dict(
            params=params, fold_count=len(fold_rows), rows=len(rows),
            evaluated_rows=sum(1 for r in rows if str(r.get("evaluated")).lower() == "true"),
            insufficient_rows=sum(1 for r in rows if r.get("insufficient_sample")),
            setup_sec=setup_sec, boundary_checks=checks,
            all_boundary_checks_pass=all(checks.values()),
            variant_summary=variant_summary,
            evidence_state="真实", qualification_state="未知",
            claim_status="FAIL_CLOSED_EVIDENCE_GAP_BLOCKED",
        )
        print(f"[worker] {name} done {now()} folds={len(fold_rows)} rows={len(rows)} "
              f"evaluated={scheme_results[name]['evaluated_rows']} sec={setup_sec}", flush=True)

    db_st1 = DB_PATH.stat()
    end_snap = snapshot()
    result = dict(
        generated_at=now(), research_version="v2.5.0-R8",
        continuation_version="v2.5.0-R8-resume-20261229",
        status="HOLD / Research Only",
        execution_status="EXECUTED_PROXY_DEGRADED",
        execution_classification=("可执行代理验证：在本地只读真实历史库上执行的500/1000日走步；"
                                  "因历史逐日ST、官方两融、自由流通股本缺失触发FAIL_CLOSED，"
                                  "资格状态为未知，不等同真正完整无偏回测"),
        true_complete_backtest=False,
        not_claimed=["真正完整回测", "无偏差真实样本外通过", "可交易业绩", "XG3多期历史业绩"],
        untested_items=["XG3多期历史走步（仅20261218单期固定名单）",
                        "历史逐日ST/官方两融/自由流通股本的完整PIT验证",
                        "通达信客户端公式编译"],
        pit_gate_status=dict(G_03="FAIL_CLOSED", G_04="FAIL_CLOSED", G_05="FAIL_CLOSED",
                             affected_strategies=["XG1", "XG2", "XG3", "XG4"],
                             note="缺失历史资格使本走步结果只能作为研究代理验证，维持HOLD"),
        design=dict(schemes=SCHEMES, purge_embargo_days=40, holding_days=20,
                    max_defer_days=20, cost_scenario="baseline",
                    cost_assumption="佣金0.05%买卖双向+过户费0.001%双向+卖方印花税历史分段+单边滑点10bp",
                    overlap_declaration=("相邻fold训练/验证窗随时间滚动重叠；测试窗严格不重叠；"
                                         "wf500与wf1000分别独立报告，不合并样本计数"),
                    boundary_suspension_note="沿用R7撮合：停牌/跌停顺延、窗口边界待退出剔除；逐折统计defer与purge"),
        resource=dict(start=start_snap, end=end_snap, threshold_gib=THRESHOLD_GIB),
        db_stat=dict(before=db_st0.st_size, after=db_st1.st_size,
                     unchanged=(db_st0.st_size == db_st1.st_size
                                and abs(db_st0.st_mtime - db_st1.st_mtime) < 1e-6),
                     evidence_state="真实"),
        scan=dict(sec=scan_sec, signals=len(scan.get("signals", [])),
                  kept_stock_data=len(scan.get("stock_map", {})), evidence_state="真实"),
        schemes=scheme_results,
        worker_process=dict(rss_mb=None),
    )
    try:
        result["worker_process"]["rss_mb"] = round(psutil.Process().memory_info().rss / (1024 ** 2), 2)
    except Exception:
        pass
    write_json(out_dir / "walkforward_continuation_results.json", result)
    print(f"[worker] finished {now()} DB unchanged={result['db_stat']['unchanged']}", flush=True)
    return 0


def parent_main(out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    status_path = out_dir / "walkforward_continuation_status.json"
    start = snapshot()
    heavy = other_heavy({os.getpid()})
    pre = dict(generated_at=now(), start_resource=start, threshold_gib=THRESHOLD_GIB,
               other_heavy_backtests=heavy)
    if start["available_gib"] < THRESHOLD_GIB or heavy:
        reason = []
        if start["available_gib"] < THRESHOLD_GIB:
            reason.append(f"available {start['available_gib']} GiB < {THRESHOLD_GIB} GiB")
        if heavy:
            reason.append(f"other heavy processes active: {[x['pid'] for x in heavy]}")
        payload = dict(pre, execution_status="PAUSED_RESOURCE_GATE", executed=False,
                       reason="; ".join(reason),
                       evidence_state="未测试",
                       note="重任务未启动；原始R7/R8证据与数据库未改动，阶段证据保留")
        write_json(status_path, payload)
        print("PAUSED_RESOURCE_GATE:", payload["reason"])
        return 0

    log_path = out_dir / "walkforward_continuation_worker.log"
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    cmd = [sys.executable, "-B", str(Path(__file__).resolve()), "--worker", "--out", str(out_dir)]
    t0 = time.time()
    with open(log_path, "w", encoding="utf-8", errors="replace") as logf:
        proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env, stdout=logf, stderr=subprocess.STDOUT)
        min_avail = start["available_gib"]
        samples = [start]
        paused_reason = None
        while proc.poll() is None:
            time.sleep(POLL_SEC)
            s = snapshot()
            samples.append(s)
            min_avail = min(min_avail, s["available_gib"])
            if s["available_gib"] < THRESHOLD_GIB:
                paused_reason = f"available memory {s['available_gib']} GiB fell below {THRESHOLD_GIB} GiB during worker"
                break
            oh = other_heavy({os.getpid(), proc.pid})
            if oh:
                paused_reason = f"other heavy process appeared during worker: {[x['pid'] for x in oh]}"
                break
        if paused_reason:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=15)
            payload = dict(pre, execution_status="PAUSED_RESOURCE_BELOW_GATE",
                           executed=False, reason=paused_reason,
                           min_available_gib=round(min_avail, 3),
                           samples_tail=samples[-12:], elapsed_sec=round(time.time() - t0, 2),
                           worker_returncode=proc.returncode,
                           log=str(log_path), evidence_state="未测试",
                           note="执行中触发资源/并发门禁，worker已安全终止；未写入部分结果，数据库只读")
            write_json(status_path, payload)
            print("PAUSED_RESOURCE_BELOW_GATE:", paused_reason)
            return 0
    rc = proc.returncode
    elapsed = round(time.time() - t0, 2)
    result_path = out_dir / "walkforward_continuation_results.json"
    payload = dict(pre, execution_status="EXECUTED_OK" if (rc == 0 and result_path.exists()) else "FAILED",
                   executed=bool(rc == 0 and result_path.exists()), returncode=rc,
                   elapsed_sec=elapsed, min_available_gib=round(min_avail, 3),
                   samples_tail=samples[-12:], log=str(log_path),
                   result_file=(str(result_path) if result_path.exists() else None),
                   evidence_state="真实" if rc == 0 and result_path.exists() else "未测试")
    write_json(status_path, payload)
    print("worker finished:", payload["execution_status"], "rc:", rc, "elapsed:", elapsed,
          "min_avail:", payload["min_available_gib"])
    return 0 if payload["executed"] else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", action="store_true")
    ap.add_argument("--out", default=str(CONT))
    args = ap.parse_args()
    if args.worker:
        try:
            return worker_main(args.out)
        except Exception:
            traceback.print_exc()
            return 1
    return parent_main(args.out)


if __name__ == "__main__":
    raise SystemExit(main())
