"""Purged walk-forward evaluation and annual performance segmentation (R6).

R6 changes:
* removed the ``max_folds_per_mode=4`` cap that truncated testing at
  2020-11-09; folds now step by ``step_days`` until ``asof`` and cover the
  full 2018-2026 evaluable window (a partial final fold is added when the
  tail after the last full fold exceeds the purge horizon);
* because production parameters are frozen (no train/valid fitting),
  rolling and expanding test windows coincide; the engine emits one
  non-redundant fold set and records both ``train_rows_rolling`` and the
  true ``train_rows_expanding = train_e - train_s + 1`` per fold instead of
  duplicating identical test results;
* annual 2016-2026 performance is derived from continuous full-window NAVs.
"""
import hashlib
import math

import numpy as np

from .config import portfolio_settings
from .metrics import (COMPLETED_STATUSES, aggregate_group, annualized_sharpe,
                      apply_bench_cost, benchmark_window, cagr_pct,
                      max_drawdown_pct, stratum_stats, survivorship_stats)
from .portfolio import run_portfolio
from .signals import VARIANT_META


def _window_days(calendar, start, end):
    return [int(d) for d in calendar if int(start) <= int(d) <= int(end)]


def filter_window_signals(records, window_name, start, end, calendar,
                          holding_days, purge_days, embargo_days, max_defer_days=0):
    days = _window_days(calendar, start, end)
    if not days:
        return [], dict(window_days=0, purge_dropped=0, embargo_dropped=0,
                        rule="none",
                        purge_horizon=max(int(holding_days), int(purge_days),
                                          int(holding_days) + int(max_defer_days)),
                        embargo_cut=None, purge_max_day=None, eval_start=int(start))
    horizon = max(int(holding_days), int(purge_days),
                  int(holding_days) + int(max_defer_days))
    out = []
    purge_dropped = embargo_dropped = 0
    embargo_cut = None
    purge_max_day = None
    if window_name in ("valid_2021_2023", "test_2024_2026") and int(embargo_days) > 0:
        embargo_cut = days[min(int(embargo_days), len(days) - 1)]
    if window_name in ("train_2016_2020", "valid_2021_2023"):
        max_sig_pos = len(days) - 1 - horizon
        if max_sig_pos >= 0:
            purge_max_day = days[max_sig_pos]
    for rec in records:
        d = int(rec["signal_date"])
        if not (int(start) <= d <= int(end)):
            continue
        if embargo_cut is not None and d < embargo_cut:
            embargo_dropped += 1
            continue
        if purge_max_day is not None and d > purge_max_day:
            purge_dropped += 1
            continue
        out.append(rec)
    rule = "none"
    if purge_max_day is not None or embargo_cut is not None:
        rule = f"purge_tail_{horizon}d;embargo_head_{embargo_days}d"
    eval_start = embargo_cut if embargo_cut is not None else int(start)
    return out, dict(window_days=len(days), purge_dropped=purge_dropped,
                     embargo_dropped=embargo_dropped, rule=rule,
                     purge_horizon=horizon, embargo_cut=embargo_cut,
                     purge_max_day=purge_max_day, eval_start=eval_start)


def simulate_with_boundary_purge(signals, stock_map, calendar, start, end, cost,
                                 holding_days, capacity, portfolio_cfg,
                                 purge_enabled, limit_policy_mode="optimistic",
                                 delisting_recovery_rate=1.0):
    """Run portfolio and purge trades whose deferred exit crosses the fold."""
    cal_pos = {int(d): i for i, d in enumerate(calendar)}
    current = list(signals)
    dropped_total = 0
    trades, nav = [], []
    for _ in range(10):
        trades, nav = run_portfolio(
            current, stock_map, calendar, start, end, cost,
            capacity=capacity, holding_days=holding_days,
            limit_policy_mode=limit_policy_mode,
            delisting_recovery_rate=delisting_recovery_rate, **portfolio_cfg)
        if not purge_enabled:
            break
        pending_keys = {(int(t["signal_date"]), str(t["symbol"]))
                        for t in trades if t.get("status") == "待退出"}
        if not pending_keys:
            break
        dropped_total += sum(1 for t in trades if t.get("status") == "待退出")
        current = [r for r in current
                   if (int(r["signal_date"]), str(r["symbol"])) not in pending_keys]
        if not current:
            trades, nav = [], []
            break
    horizons = []
    for t in trades:
        if t.get("status") in COMPLETED_STATUSES and t.get("exit_date") is not None:
            s = cal_pos.get(int(t["signal_date"]))
            e = cal_pos.get(int(t["exit_date"]))
            if s is not None and e is not None:
                t["actual_exit_horizon"] = int(e - s)
                horizons.append(int(e - s))
    unresolved = [t for t in trades if t.get("status") == "待退出"] if purge_enabled else []
    if unresolved:
        trades = [t for t in trades if t.get("status") != "待退出"]
    return dict(trades=trades, nav=nav, purged=dropped_total,
                unresolved_pending=len(unresolved),
                actual_exit_horizon_max=max(horizons) if horizons else None,
                actual_exit_horizon_mean=round(float(np.mean(horizons)), 3) if horizons else None)


def build_walk_forward_folds(calendar, config):
    """Build a single non-redundant purged walk-forward fold set.

    Each fold fixes the common evaluation geometry (rolling and expanding
    share the same ``train_end`` hence the same valid/test windows) and
    records both training-length conventions.  No per-mode fold cap is
    applied: stepping continues until ``asof`` is covered.
    """
    wf = config.get("walk_forward") or {}
    if not wf.get("enabled", False):
        return []
    cal = [int(d) for d in calendar
           if int(config.get("start_date", 20160101)) <= int(d) <= int(config["asof"])]
    if not cal:
        return []
    train_days = int(wf.get("train_days", 500))
    valid_days = int(wf.get("valid_days", 120))
    test_days = int(wf.get("test_days", 120))
    step_days = int(wf.get("step_days", 120))
    if min(train_days, valid_days, test_days, step_days) <= 0:
        return []
    holding = int(config.get("holding_days", 20))
    horizon = max(holding, int(config.get("purge_days", 20)),
                  holding + int(config.get("max_defer_days", 0)))
    modes = list(wf.get("modes", ["rolling", "expanding"]))
    folds = []
    fid = 0
    while True:
        train_s_roll = fid * step_days
        train_e = train_s_roll + train_days - 1
        if train_e >= len(cal):
            break
        valid_s = train_e + 1 + horizon
        valid_e = valid_s + valid_days - 1
        test_s = valid_e + 1 + horizon
        if test_s >= len(cal):
            break
        planned_test_e = test_s + test_days - 1
        if planned_test_e < len(cal):
            test_e = planned_test_e
            partial = False
        else:
            test_e = len(cal) - 1
            partial = True
        test_rows_actual = test_e - test_s + 1
        if test_rows_actual <= horizon:
            break
        train_rows_rolling = train_e - train_s_roll + 1
        train_rows_expanding = train_e - 0 + 1
        folds.append(dict(
            fold_id=f"wf_{fid:02d}", mode="purged_walk_forward", fold_index=fid,
            configured_modes=",".join(str(m) for m in modes),
            train_start=int(cal[0]), train_end=int(cal[train_e]),
            train_start_rolling=int(cal[train_s_roll]),
            train_end_rolling=int(cal[train_e]),
            train_rows_rolling=int(train_rows_rolling),
            train_start_expanding=int(cal[0]),
            train_end_expanding=int(cal[train_e]),
            train_rows_expanding=int(train_rows_expanding),
            train_rows=int(train_rows_expanding),
            valid_start=int(cal[valid_s]), valid_end=int(cal[valid_e]),
            valid_rows=int(valid_days),
            test_start=int(cal[test_s]), test_end=int(cal[test_e]),
            test_rows=int(test_rows_actual),
            test_days_planned=int(test_days),
            partial_final_fold=bool(partial),
            purge_horizon_days=int(horizon),
            purge_gap=int(horizon),
            purge_gap_1=int(valid_s - train_e - 1),
            purge_gap_2=int(test_s - valid_e - 1),
            sample_blind_status="viewed_non_blind",
        ))
        fid += 1
    return folds


def evaluate_walk_forward(scan, config, progress=False):
    """Evaluate the single purged walk-forward fold set on test segments."""
    wf = config.get("walk_forward") or {}
    folds = build_walk_forward_folds(scan["calendar"], config)
    fold_rows = [dict(f) for f in folds]
    if not folds:
        return [], fold_rows
    signals = scan["signals"]
    stock_map = scan["stock_map"]
    calendar = scan["calendar"]
    index_close = scan["index_close"]
    cost_scenarios = config["cost_scenarios"]
    cost_name = wf.get("cost_scenario", "baseline")
    cost = cost_scenarios.get(cost_name, next(iter(cost_scenarios.values())))
    capacity = int(wf.get("capacity", config["default_capacity"]))
    holding = int(config["holding_days"])
    portfolio_cfg = portfolio_settings(config)
    limit_mode = str(config.get("limit_policy", "optimistic"))
    recovery = float(config.get("delisting_recovery_rate", 1.0))
    variants = {}
    for rec in signals:
        variants.setdefault(rec["variant_key"], []).append(rec)
    horizon = max(holding, int(config.get("purge_days", 20)),
                  holding + int(config.get("max_defer_days", 0)))
    rows = []
    for fold in folds:
        test_days = _window_days(calendar, fold["test_start"], fold["test_end"])
        tot_train = tot_valid = tot_test_raw = tot_test_eval = 0
        for vkey in wf.get("variants", []):
            recs = variants.get(vkey, [])
            train_n = sum(1 for r in recs
                          if fold["train_start"] <= int(r["signal_date"]) <= fold["train_end"])
            valid_n = sum(1 for r in recs
                          if fold["valid_start"] <= int(r["signal_date"]) <= fold["valid_end"])
            raw_test = [r for r in recs
                        if fold["test_start"] <= int(r["signal_date"]) <= fold["test_end"]]
            max_sig_pos = len(test_days) - 1 - horizon
            if max_sig_pos >= 0:
                cutoff = test_days[max_sig_pos]
                test_keep = [r for r in raw_test if int(r["signal_date"]) <= cutoff]
            else:
                test_keep = []
            purged_tail = len(raw_test) - len(test_keep)
            tot_train += train_n
            tot_valid += valid_n
            tot_test_raw += len(raw_test)
            tot_test_eval += len(test_keep)
            meta = VARIANT_META.get(vkey, ("XG3", "mainboard", vkey, "fixed"))
            row = dict(
                fold_id=fold["fold_id"], mode=fold["mode"], fold_index=fold["fold_index"],
                train_start_rolling=fold["train_start_rolling"],
                train_end_rolling=fold["train_end_rolling"],
                train_rows_rolling=fold["train_rows_rolling"],
                train_start_expanding=fold["train_start_expanding"],
                train_end_expanding=fold["train_end_expanding"],
                train_rows_expanding=fold["train_rows_expanding"],
                train_start=fold["train_start"], train_end=fold["train_end"],
                train_rows=fold["train_rows"],
                valid_start=fold["valid_start"], valid_end=fold["valid_end"],
                valid_rows=fold["valid_rows"],
                test_start=fold["test_start"], test_end=fold["test_end"],
                test_rows=fold["test_rows"], test_days_planned=fold["test_days_planned"],
                partial_final_fold=fold["partial_final_fold"],
                purge_horizon_days=fold["purge_horizon_days"],
                purge_gap=fold["purge_gap"],
                variant_key=vkey, strategy=meta[0], scope=meta[1],
                cost_scenario=cost_name, capacity=capacity, limit_policy=limit_mode,
                delisting_recovery_rate=recovery,
                sample_blind_status="viewed_non_blind",
                train_signal_rows=train_n, valid_signal_rows=valid_n,
                test_signal_rows_raw=len(raw_test), test_signal_rows_evaluated=len(test_keep),
                test_purged_tail_signals=purged_tail,
            )
            if not test_keep:
                row.update(dict(evaluated=False, signals=0, completed_trades=0,
                                nav_total_return_pct=None, net_mean_pct=None,
                                benchmark_total_return_pct=None, excess_return_pct=None,
                                insufficient_sample=True, statistical_inference="insufficient_sample"))
                rows.append(row)
                continue
            sim = simulate_with_boundary_purge(
                test_keep, stock_map, calendar, fold["test_start"], fold["test_end"],
                cost, holding, capacity, portfolio_cfg, True,
                limit_policy_mode=limit_mode, delisting_recovery_rate=recovery)
            bench = benchmark_window(index_close, test_days)
            bench = apply_bench_cost(bench, cost)
            agg = aggregate_group(
                sim["trades"], sim["nav"], bench, capacity,
                risk_free=config.get("risk_free_rate", 0.0),
                annualization=config.get("annualization", 252),
                bootstrap_cfg=config.get("bootstrap", {}),
                regime="all", enforce_insufficient=True, holding_days=holding)
            row.update(dict(
                evaluated=True,
                purge_after_sim_dropped=sim["purged"],
                actual_exit_horizon_max=sim["actual_exit_horizon_max"],
                **stratum_stats(sim["trades"]), **survivorship_stats(sim["trades"]),
                **agg,
            ))
            rows.append(row)
        for fr in fold_rows:
            if fr["fold_id"] == fold["fold_id"]:
                fr.update(dict(train_signal_rows_all_variants=tot_train,
                               valid_signal_rows_all_variants=tot_valid,
                               test_signal_rows_raw_all_variants=tot_test_raw,
                               test_signal_rows_evaluated_all_variants=tot_test_eval))
        if progress:
            print(f"walk-forward {fold['fold_id']} done", flush=True)
    return rows, fold_rows


def simulation_signature(records, stock_map, calendar, start, end, cost,
                         holding_days, capacity, portfolio_cfg, limit_mode,
                         recovery, purge_enabled=False):
    """Content identity for an execution, including mutable bars and events."""
    digest = hashlib.sha256()

    def add(value):
        digest.update(type(value).__name__.encode("utf-8") + b":")
        if isinstance(value, np.ndarray):
            add((value.dtype.str, value.shape))
            digest.update(np.ascontiguousarray(value).tobytes())
        elif isinstance(value, dict):
            for key in sorted(value, key=repr):
                add(key)
                add(value[key])
        elif isinstance(value, (tuple, list)):
            for item in value:
                add(item)
        elif hasattr(value, "__slots__"):
            add({key: getattr(value, key) for key in value.__slots__})
        else:
            digest.update(repr(value).encode("utf-8"))
        digest.update(b";")

    add((records, calendar, int(start), int(end), cost, int(holding_days),
         int(capacity), portfolio_cfg, limit_mode, float(recovery),
         bool(purge_enabled), {"initial_capital": 1.0, "take_profit_pct": None}))
    add({symbol: stock_map.get(symbol) for symbol in sorted({r["symbol"] for r in records})})
    return digest.hexdigest()


def annual_performance(scan, config, progress=False):
    """Natural-year 2016-2026 performance from continuous full-window NAVs."""
    wf = config.get("walk_forward") or {}
    variants = list(wf.get("variants", []))
    if not variants:
        return []
    signals = scan["signals"]
    stock_map = scan["stock_map"]
    calendar = scan["calendar"]
    index_close = scan["index_close"]
    cost_scenarios = config["cost_scenarios"]
    cost_name = wf.get("cost_scenario", "baseline")
    cost = cost_scenarios.get(cost_name, next(iter(cost_scenarios.values())))
    capacity = int(wf.get("capacity", config["default_capacity"]))
    holding = int(config["holding_days"])
    portfolio_cfg = portfolio_settings(config)
    limit_mode = str(config.get("limit_policy", "optimistic"))
    recovery = float(config.get("delisting_recovery_rate", 1.0))
    windows = config.get("windows") or {}
    wname = config.get("capacity_window", "full_2016_2026")
    if wname not in windows:
        wname = next(iter(windows), None)
    if wname is None:
        return []
    wstart, wend = windows[wname]
    eval_days = _window_days(calendar, wstart, wend)
    if not eval_days:
        return []
    years = sorted({int(str(d)[:4]) for d in eval_days})
    by_variant = {}
    for rec in signals:
        by_variant.setdefault(rec["variant_key"], []).append(rec)
    cache = scan.get("_annual_cache", {}) if isinstance(scan, dict) else {}
    rows = []
    for vkey in variants:
        recs = by_variant.get(vkey, [])
        meta = VARIANT_META.get(vkey, ("XG3", "mainboard", vkey, "fixed"))
        cached = cache.get(vkey)
        signature = simulation_signature(recs, stock_map, calendar, wstart, wend,
            cost, holding, capacity, portfolio_cfg, limit_mode, recovery)
        if isinstance(cached, dict) and cached.get("signature") == signature:
            trades, nav_rows = cached["trades"], cached["nav"]
        else:
            trades, nav_rows = run_portfolio(
                recs, stock_map, calendar, wstart, wend, cost, capacity=capacity,
                holding_days=holding, limit_policy_mode=limit_mode,
                delisting_recovery_rate=recovery, **portfolio_cfg)
        nav_by_date = {int(r["date"]): float(r["nav"]) for r in nav_rows}
        initial_nav = 1.0
        prev_year_nav = initial_nav
        last_index_close = None
        for year in years:
            year_days = [d for d in eval_days if int(str(d)[:4]) == year]
            if not year_days:
                continue
            ynavs = [nav_by_date[d] for d in year_days if d in nav_by_date]
            ysignals = [r for r in recs if int(str(r["signal_date"])[:4]) == year]
            ycompleted = [t for t in trades
                          if t.get("status") in COMPLETED_STATUSES
                          and t.get("net_return_pct") is not None
                          and t.get("exit_date") is not None
                          and int(str(t["exit_date"])[:4]) == year]
            if ynavs:
                start_nav = prev_year_nav
                eq = [start_nav] + ynavs
                year_ret = (ynavs[-1] / start_nav - 1.0) * 100.0 if start_nav > 0 else None
                year_dd = max_drawdown_pct(np.array(eq, dtype=float))
                prev_year_nav = ynavs[-1]
            else:
                year_ret = None
                year_dd = None
            idx_vals = [index_close.get(d) for d in year_days if index_close.get(d)]
            if idx_vals:
                if last_index_close is not None and last_index_close > 0:
                    bench_ret = (idx_vals[-1] / last_index_close - 1.0) * 100.0
                else:
                    bench_ret = None
                last_index_close = idx_vals[-1]
            else:
                bench_ret = None
            nets = np.array([float(t["net_return_pct"]) for t in ycompleted], dtype=float)
            rows.append(dict(
                variant_key=vkey, strategy=meta[0], scope=meta[1],
                year=int(year), window=wname, cost_scenario=cost_name,
                capacity=capacity, limit_policy=limit_mode,
                delisting_recovery_rate=recovery,
                signals=len(ysignals),
                signal_days=len({int(r["signal_date"]) for r in ysignals}),
                completed_trades=len(ycompleted),
                net_mean_pct=round(float(np.mean(nets)), 4) if len(nets) else None,
                net_median_pct=round(float(np.median(nets)), 4) if len(nets) else None,
                nav_year_return_pct=round(float(year_ret), 4) if year_ret is not None else None,
                nav_year_maxdd_pct=round(float(year_dd), 4) if year_dd is not None else None,
                benchmark_year_return_pct=round(float(bench_ret), 4) if bench_ret is not None else None,
                excess_year_pct=(round(float(year_ret - bench_ret), 4)
                                 if year_ret is not None and bench_ret is not None else None),
                low_sample=bool(len({int(r["signal_date"]) for r in ysignals}) < 20),
                sample_blind_status="viewed_non_blind",
            ))
        if progress:
            print(f"annual {vkey} done", flush=True)
    return rows
