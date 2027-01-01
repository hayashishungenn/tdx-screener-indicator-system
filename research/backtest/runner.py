"""End-to-end R6 research orchestrator (signals, backtests, ablations, diagnostics)."""
import csv
import time

import numpy as np

from .config import portfolio_settings
from .data import (connect_ro, coverage_stats, load_calendar, load_financials,
                   load_index_bars, load_index_close, load_stock_data,
                   load_stock_meta)
from .diagnostics import (accumulate_filter_funnel, delisting_recovery_sensitivity,
                          evaluate_xg3_fixed, experiment_registry,
                          load_xg3_sample, min_commission_rows,
                          multiple_testing_summary, real_capital_scenarios,
                          xg3_capital_scenarios, xg3_trade_breakdown,
                          _xg3_benchmarks, xg4_subtrigger_diagnostics)
from .metrics import (COMPLETED_STATUSES, aggregate_group,
                      aligned_regime_benchmark, apply_bench_cost,
                      benchmark_window, regime_map, stratum_stats,
                      survivorship_stats)
from .portfolio import run_portfolio
from .rules import build_rule_registry
from .signals import (VARIANT_META, compute_indicators,
                      extract_signal_records, filter_funnel_masks)
from .walkforward import (annual_performance, build_walk_forward_folds,
                          evaluate_walk_forward, filter_window_signals,
                          simulate_with_boundary_purge, simulation_signature)

# Backward-compatible aliases used by earlier regression suites.
_apply_bench_cost = apply_bench_cost
_portfolio_settings = portfolio_settings
_simulate_with_boundary_purge = simulate_with_boundary_purge
_survivorship_stats = survivorship_stats
_stratum_stats = stratum_stats


def scan_all(db_path, config, sample_symbols=(), progress=True):
    t0 = time.time()
    con = connect_ro(db_path)
    asof = int(config["asof"])
    calendar = load_calendar(con, start=int(config["lookback_start"]), end=asof)
    index_close = load_index_close(con, "sh000300", start=int(config["lookback_start"]), end=asof)
    index_bars = load_index_bars(con, "sh000300", start=int(config["lookback_start"]), end=asof)
    meta = load_stock_meta(con)
    fin_map = load_financials(con, asof)
    from .data import load_share_capital_series
    cap_anomalies = []
    cap_series = load_share_capital_series(con, asof, anomalies_out=cap_anomalies)
    sample_set = {str(s) for s in sample_symbols}
    signals = []
    stock_map = {}
    bypf_counts = {"BYPF_basic": 0, "BYPF_gate": 0}
    scanned = 0
    skipped = 0
    scanned_by_board = {}
    delisted_scanned = 0
    delisted_skipped = 0
    skip_stats = {}
    funnel_raw = {}
    start_date = int(config["start_date"])
    for m in meta:
        if not m.get("is_scannable_board", m["is_legacy_board"]):
            continue
        sd = load_stock_data(con, m, start=int(config["lookback_start"]), end=asof,
                             cap_series=cap_series, fin_map=fin_map,
                             skip_stats=skip_stats)
        scanned += 1
        scanned_by_board[m["board"]] = scanned_by_board.get(m["board"], 0) + 1
        if m["active_status"] == "delisted":
            delisted_scanned += 1
        if sd is None or len(sd.dates) < 61:
            skipped += 1
            if m["active_status"] == "delisted":
                delisted_skipped += 1
            continue
        ind = compute_indicators(sd)
        recs, arrays = extract_signal_records(sd, ind, start=start_date, end=asof)
        bypf_counts["BYPF_basic"] += int(np.sum(arrays["BYPF_basic"] & (sd.dates >= start_date)))
        bypf_counts["BYPF_gate"] += int(np.sum(arrays["BYPF_gate"] & (sd.dates >= start_date)))
        # R6-B4: accumulate delisted/active filter-funnel stage counts.
        window_mask = (sd.dates >= start_date) & (sd.dates <= asof)
        funnel = filter_funnel_masks(sd, arrays)
        flag = "active" if bool(sd.is_active) else "delisted"
        for key, info in funnel.items():
            slot = funnel_raw.setdefault(
                key, {"active": [0] * 5, "delisted": [0] * 5,
                      "top_ok_applied": bool(info["top_ok_applied"])})
            for order, (_stage, mask) in enumerate(info["stages"]):
                slot[flag][order] += int(np.sum(np.asarray(mask, dtype=bool) & window_mask))
        if recs or m["symbol"] in sample_set:
            stock_map[m["symbol"]] = sd.to_exec()
            signals.extend(recs)
        if progress and scanned % 500 == 0:
            print(f"scanned {scanned}/{len(meta)} signals={len(signals)} "
                  f"elapsed={time.time() - t0:.1f}s", flush=True)
    main_counts = {}
    for rec in signals:
        if rec["variant_key"] == "XG1_main":
            d = int(rec["signal_date"])
            main_counts[d] = main_counts.get(d, 0) + 1
    extra = []
    for rec in list(signals):
        if rec["variant_key"] != "XG1_legacy":
            continue
        cnt = main_counts.get(int(rec["signal_date"]), 0)
        for key, name, cond in (
            ("XG1_legacy_resonance_ge5", "ablation_resonance_ge5", cnt >= 5),
            ("XG1_legacy_resonance_ge10", "ablation_resonance_ge10", cnt >= 10),
            ("XG1_legacy_isolated_lt5", "ablation_isolated_lt5", cnt < 5),
        ):
            if cond:
                r = dict(rec)
                r["variant_key"] = key
                r["variant"] = name
                r["kind"] = "same_day_mainboard_count"
                r["resonance_count"] = cnt
                extra.append(r)
    signals.extend(extra)
    cov = coverage_stats(con, asof, meta, fin_map)
    con.close()
    cov.update(dict(
        calendar_start=int(calendar[0]) if calendar else None,
        calendar_end=int(calendar[-1]) if calendar else None,
        calendar_days_2016_plus=int(sum(1 for d in calendar if d >= 20160101)),
        index_symbol="sh000300",
        index_days=int(len(index_close)),
        index_start=min(index_close) if index_close else None,
        index_end=max(index_close) if index_close else None,
        scanned_stocks=scanned,
        scanned_by_board=scanned_by_board,
        delisted_scanned=delisted_scanned,
        delisted_skipped_short_history=delisted_skipped,
        skipped_short_history=skipped,
        skipped_invalid_ohlc=int(skip_stats.get("invalid_nonpositive_ohlc", 0)),
        skipped_adjust_anomaly=int(skip_stats.get("adjust_anomaly", 0)),
        skip_stats=dict(skip_stats),
        skip_note=("R6-P2-1: 因任一历史bar原始OHLC非正或除权异常而跳过的标的按原因汇总计数，"
                   "不记录代码；短历史跳过仍单独统计"),
        kept_stock_data=len(stock_map),
        signal_records=len(signals),
        bypf_counts=bypf_counts,
        share_capital_anomalies=cap_anomalies,
        share_capital_anomaly_count=len(cap_anomalies),
        elapsed_scan_sec=round(time.time() - t0, 2),
    ))
    return dict(signals=signals, stock_map=stock_map, calendar=calendar,
                index_close=index_close, index_bars=index_bars,
                coverage=cov, meta=meta, filter_funnel_raw=funnel_raw)


def _window_days(calendar, start, end):
    return [int(d) for d in calendar if int(start) <= int(d) <= int(end)]


def _row_common(config, cov, portfolio_cfg, strategy, holding, purge_info,
                limit_mode, cost, cname, wname, wstart, wend):
    return dict(
        window=wname, window_start=int(wstart), window_end=int(wend),
        eval_start=int(purge_info.get("eval_start", wstart)), eval_end=int(wend),
        cost_scenario=cname, cost_label=cost.get("label", cname),
        cost_schedule_rule=("decomposed raw-price execution: commission + rule-table transfer fee + "
                            "rule-table stamp duty(sell side) + slippage; minimum commission on commission only; "
                            "slippage clamped to legal daily price limits"),
        fee_rule_policy=config.get("fee_rule_policy"),
        fee_rule_table_applied=bool(cost.get("use_fee_rule_table")),
        limit_policy=limit_mode,
        delisting_recovery_rate=float(config.get("delisting_recovery_rate", 1.0)),
        historical_st_status="unknown",
        historical_st_coverage=cov["historical_st_coverage"],
        historical_st_limit_pct_rule=cov.get("historical_st_limit_pct_rule"),
        historical_margin_coverage=(1.0 if strategy == "XG3" else cov["historical_margin_coverage"]),
        historical_margin_note=("XG3固定样本仅20261218单日官方两融快照，非历史逐日；XG3仅1期，insufficient_sample"
                                if strategy == "XG3" else cov["historical_margin_note"]),
        historical_free_float_coverage=cov["historical_free_float_coverage"],
        gbbq_lagging_share=cov["gbbq_lagging_share"],
        gbbq_after_max_date_coverage=cov.get("gbbq_after_max_date_coverage"),
        sample_blind_status=("viewed_non_blind" if int(wend) <= 20261228 else "pre_registered_blind"),
        experiment_registry_version=config.get("experiment_registry_version"),
        capacity=int(config["default_capacity"]),
        holding_days=holding,
        allocation_mode=portfolio_cfg["allocation_mode"],
        min_entry_slot_ratio=portfolio_cfg["min_entry_slot_ratio"],
        min_commission_yuan=portfolio_cfg["min_commission_yuan"],
        lot_size=portfolio_cfg.get("lot_size"),
        initial_capital=1.0,
    )


def evaluate_all(scan, config, progress=True):
    t0 = time.time()
    signals = scan["signals"]
    stock_map = scan["stock_map"]
    calendar = scan["calendar"]
    index_close = scan["index_close"]
    index_bars = scan.get("index_bars") or {}
    asof = int(config["asof"])
    reg = regime_map(index_close, calendar, int(config["start_date"]), asof)
    cov = scan["coverage"]
    portfolio_cfg = portfolio_settings(config)
    rows = []
    capacity_rows = []
    variants = {}
    for rec in signals:
        variants.setdefault(rec["variant_key"], []).append(rec)
    cost_scenarios = config["cost_scenarios"]
    default_capacity = int(config["default_capacity"])
    base_cost_name = "baseline" if "baseline" in cost_scenarios else next(iter(cost_scenarios))
    max_defer = int(config.get("max_defer_days", 0))
    limit_mode = str(config.get("limit_policy", "optimistic"))
    recovery = float(config.get("delisting_recovery_rate", 1.0))
    capacity_window = config.get("capacity_window", "full_2016_2026")
    if capacity_window not in (config.get("windows") or {}):
        capacity_window = next(iter(config.get("windows") or {}), None)
    annual_cache = scan.setdefault("_annual_cache", {})
    for vkey in sorted(variants):
        meta = VARIANT_META.get(vkey, ("XG3", "mainboard", vkey, "fixed"))
        strategy, scope, variant_name, kind = meta
        recs_all = variants[vkey]
        holding = int(config["xg3_holding_days"] if strategy == "XG3" else config["holding_days"])
        for wname, (wstart, wend) in config["windows"].items():
            filtered, purge_info = filter_window_signals(
                recs_all, wname, wstart, wend, calendar, holding,
                config["purge_days"], config["embargo_days"], max_defer_days=max_defer)
            if not filtered:
                continue
            eval_start = int(purge_info.get("eval_start", wstart))
            eval_days = _window_days(calendar, eval_start, wend)
            bench_full = benchmark_window(index_close, eval_days)
            purge_enabled = purge_info.get("purge_max_day") is not None
            f242_cov = round(sum(1 for r in filtered if r.get("has_holder")) / len(filtered), 6)
            for cname, cost in cost_scenarios.items():
                bench_full_cost = apply_bench_cost(bench_full, cost)
                sim_all = simulate_with_boundary_purge(
                    filtered, stock_map, calendar, eval_start, wend, cost,
                    holding, default_capacity, portfolio_cfg, purge_enabled,
                    limit_policy_mode=limit_mode, delisting_recovery_rate=recovery)
                trades_all, nav_all = sim_all["trades"], sim_all["nav"]
                if (wname == capacity_window and cname == base_cost_name
                        and vkey in (config.get("walk_forward") or {}).get("variants", [])):
                    annual_cache[vkey] = dict(
                        signature=simulation_signature(filtered, stock_map, calendar,
                            eval_start, wend, cost, holding, default_capacity,
                            portfolio_cfg, limit_mode, recovery, purge_enabled),
                        trades=trades_all, nav=nav_all)
                for regime in ("all", "strong", "weak"):
                    if regime == "all":
                        sub_trades, sub_nav = trades_all, nav_all
                        bench = bench_full_cost
                        sub_sim = sim_all
                    else:
                        sub_signals = [r for r in filtered
                                       if reg.get(int(r["signal_date"])) == regime]
                        if not sub_signals:
                            continue
                        sub_sim = simulate_with_boundary_purge(
                            sub_signals, stock_map, calendar, eval_start, wend, cost,
                            holding, default_capacity, portfolio_cfg, purge_enabled,
                            limit_policy_mode=limit_mode, delisting_recovery_rate=recovery)
                        sub_trades, sub_nav = sub_sim["trades"], sub_sim["nav"]
                        bench = aligned_regime_benchmark(
                            bench_full, reg, regime, eval_days, cost=cost,
                            index_bars=index_bars)
                    if not sub_trades and not sub_nav:
                        continue
                    agg = aggregate_group(
                        sub_trades, sub_nav, bench, default_capacity,
                        risk_free=config.get("risk_free_rate", 0.0),
                        annualization=config.get("annualization", 252),
                        bootstrap_cfg=config.get("bootstrap", {}),
                        regime=regime, regime_by_date=reg,
                        enforce_insufficient=True, holding_days=holding)
                    surv = survivorship_stats(sub_trades)
                    common = _row_common(config, cov, portfolio_cfg, strategy, holding,
                                         purge_info, limit_mode, cost, cname, wname, wstart, wend)
                    common["eval_start"] = int(eval_start)
                    rows.append(dict(
                        strategy=strategy, scope=scope, variant=variant_name,
                        variant_key=vkey, variant_kind=kind,
                        baseline_semantics=("wide_bound_no_current_st_filter"
                                            if kind.startswith("frozen_formula") else kind),
                        regime=regime,
                        regime_rule=("CSI300 close>=MA200 strong else weak; T-1 lagged "
                                     "regime-conditional portfolio; benchmark uses T-1 state with "
                                     "T-open aligned execution (prev_close_to_close comparison kept), "
                                     "switch-leg costs and gross comparison; holding-day stats include "
                                     "open_positions>0 days; full-window Sharpe includes cash days; "
                                     "exact daily P&L attribution with independent cross-state carryover"),
                        purge_rule=purge_info["rule"],
                        purge_horizon=purge_info.get("purge_horizon"),
                        purge_dropped=purge_info["purge_dropped"],
                        embargo_dropped=purge_info["embargo_dropped"],
                        purge_after_sim_dropped=sub_sim["purged"],
                        actual_exit_horizon_max=sub_sim["actual_exit_horizon_max"],
                        actual_exit_horizon_mean=sub_sim["actual_exit_horizon_mean"],
                        window_days=purge_info["window_days"],
                        f242_signal_coverage=f242_cov,
                        **stratum_stats(sub_trades),
                        **surv,
                        **agg,
                        **common,
                    ))
            if progress:
                print(f"eval {vkey} {wname} done ({time.time() - t0:.1f}s)", flush=True)
    _pair_rows(rows)
    funnel_rows, funnel_summary = accumulate_filter_funnel(scan, config)
    _attach_survivorship_peers(rows, funnel_summary)
    # Capacity sensitivity: baseline variants, selected/first window, baseline cost.
    windows = config.get("windows") or {}
    if capacity_window not in windows:
        capacity_window = next(iter(windows), None)
    if capacity_window is None:
        capacity_note = "capacity sensitivity skipped: config windows empty"
        print(capacity_note, flush=True)
        for row in rows:
            row["capacity_sensitivity_note"] = capacity_note
    else:
        full_start, full_end = windows[capacity_window]
        for vkey in ("XG1_legacy", "XG2_legacy", "XG4_legacy",
                     "XG1_main", "XG2_main", "XG4_main"):
            if vkey not in variants:
                continue
            meta = VARIANT_META[vkey]
            filtered, _ = filter_window_signals(
                variants[vkey], capacity_window, full_start, full_end, calendar,
                int(config["holding_days"]), config["purge_days"], config["embargo_days"],
                max_defer_days=max_defer)
            days = _window_days(calendar, full_start, full_end)
            bench = benchmark_window(index_close, days)
            bench = apply_bench_cost(bench, cost_scenarios[base_cost_name])
            for cap in config["capacities"]:
                trades, nav_rows = run_portfolio(
                    filtered, stock_map, calendar, full_start, full_end,
                    cost_scenarios[base_cost_name], capacity=int(cap),
                    holding_days=int(config["holding_days"]),
                    limit_policy_mode=limit_mode,
                    delisting_recovery_rate=recovery, **portfolio_cfg)
                agg = aggregate_group(
                    trades, nav_rows, bench, int(cap),
                    risk_free=config.get("risk_free_rate", 0.0),
                    annualization=config.get("annualization", 252),
                    bootstrap_cfg=config.get("bootstrap", {}),
                    enforce_insufficient=True, holding_days=int(config["holding_days"]))
                surv = survivorship_stats(trades)
                capacity_rows.append(dict(
                    strategy=meta[0], scope=meta[1], variant=meta[2], variant_key=vkey,
                    window=capacity_window, cost_scenario=base_cost_name,
                    limit_policy=limit_mode, delisting_recovery_rate=recovery,
                    capacity=int(cap), allocation_mode=portfolio_cfg["allocation_mode"],
                    **stratum_stats(trades), **surv, **agg))
    scan["funnel_rows"] = funnel_rows
    scan["funnel_summary"] = funnel_summary
    return rows, capacity_rows, round(time.time() - t0, 2)


def limit_policy_sensitivity(scan, config, progress=False):
    """Optimistic upper vs conservative lower bound using the same signals."""
    signals = scan["signals"]
    stock_map = scan["stock_map"]
    calendar = scan["calendar"]
    index_close = scan["index_close"]
    index_bars = scan.get("index_bars") or {}
    asof = int(config["asof"])
    cov = scan["coverage"]
    reg = regime_map(index_close, calendar, int(config["start_date"]), asof)
    portfolio_cfg = portfolio_settings(config)
    cost_scenarios = config["cost_scenarios"]
    base_cost_name = "baseline" if "baseline" in cost_scenarios else next(iter(cost_scenarios))
    cost = cost_scenarios[base_cost_name]
    max_defer = int(config.get("max_defer_days", 0))
    recovery = float(config.get("delisting_recovery_rate", 1.0))
    variants = {}
    for rec in signals:
        variants.setdefault(rec["variant_key"], []).append(rec)
    windows = config.get("windows") or {}
    wname = config.get("capacity_window", "full_2016_2026")
    if wname not in windows:
        wname = next(iter(windows), None)
    rows = []
    if wname is None:
        return rows, "skipped: config windows empty"
    wstart, wend = windows[wname]
    target_variants = ("XG1_legacy", "XG2_legacy", "XG4_legacy",
                       "XG1_main", "XG2_main", "XG4_main")
    for mode in ("optimistic", "conservative"):
        bound_type = "optimistic_upper" if mode == "optimistic" else "conservative_lower"
        for vkey in target_variants:
            if vkey not in variants:
                continue
            meta = VARIANT_META[vkey]
            strategy, scope, variant_name, kind = meta
            holding = int(config["holding_days"])
            filtered, purge_info = filter_window_signals(
                variants[vkey], wname, wstart, wend, calendar, holding,
                config["purge_days"], config["embargo_days"],
                max_defer_days=max_defer)
            if not filtered:
                continue
            eval_start = int(purge_info.get("eval_start", wstart))
            eval_days = _window_days(calendar, eval_start, wend)
            bench_full = benchmark_window(index_close, eval_days)
            bench_full_cost = apply_bench_cost(bench_full, cost)
            purge_enabled = purge_info.get("purge_max_day") is not None
            sim_all = simulate_with_boundary_purge(
                filtered, stock_map, calendar, eval_start, wend, cost,
                holding, int(config["default_capacity"]), portfolio_cfg, purge_enabled,
                limit_policy_mode=mode, delisting_recovery_rate=recovery)
            for regime in ("all", "strong", "weak"):
                if regime == "all":
                    sub_trades, sub_nav, sub_sim = sim_all["trades"], sim_all["nav"], sim_all
                    bench = bench_full_cost
                else:
                    sub_signals = [r for r in filtered
                                   if reg.get(int(r["signal_date"])) == regime]
                    if not sub_signals:
                        continue
                    sub_sim = simulate_with_boundary_purge(
                        sub_signals, stock_map, calendar, eval_start, wend, cost,
                        holding, int(config["default_capacity"]), portfolio_cfg, purge_enabled,
                        limit_policy_mode=mode, delisting_recovery_rate=recovery)
                    sub_trades, sub_nav = sub_sim["trades"], sub_sim["nav"]
                    bench = aligned_regime_benchmark(
                        bench_full, reg, regime, eval_days, cost=cost, index_bars=index_bars)
                if not sub_trades and not sub_nav:
                    continue
                agg = aggregate_group(
                    sub_trades, sub_nav, bench, int(config["default_capacity"]),
                    risk_free=config.get("risk_free_rate", 0.0),
                    annualization=config.get("annualization", 252),
                    bootstrap_cfg=config.get("bootstrap", {}),
                    regime=regime, regime_by_date=reg, enforce_insufficient=True,
                    holding_days=holding)
                common = _row_common(config, cov, portfolio_cfg, strategy, holding,
                                     purge_info, mode, cost, base_cost_name, wname, wstart, wend)
                rows.append(dict(
                    bound_type=bound_type,
                    strategy=strategy, scope=scope, variant=variant_name,
                    variant_key=vkey, variant_kind=kind, regime=regime,
                    purge_horizon=purge_info.get("purge_horizon"),
                    purge_dropped=purge_info["purge_dropped"],
                    purge_after_sim_dropped=sub_sim["purged"],
                    **stratum_stats(sub_trades), **survivorship_stats(sub_trades),
                    **agg, **common))
            if progress:
                print(f"limit-policy {mode} {vkey} done", flush=True)
    return rows, None


def _pair_rows(rows):
    """Add paired delisted-sensitivity differences (no current-ST pairing)."""
    index = {}
    for r in rows:
        key = (r["strategy"], r["scope"], r["window"], r["cost_scenario"],
               r["regime"], r["capacity"])
        index[(r["variant_key"],) + key] = r
    for r in rows:
        vk = r["variant_key"]
        key_tail = (r["strategy"], r["scope"], r["window"], r["cost_scenario"],
                    r["regime"], r["capacity"])
        if vk.endswith("_price_only_all"):
            active_key = vk[:-len("_all")] + "_active"
            active = index.get((active_key,) + key_tail)
            r["paired_active_variant_key"] = active_key if active is not None else None
            if active is not None:
                r["delisted_sensitivity_gap_signals"] = r["signals"] - active["signals"]
                r["delisted_sensitivity_gap_completed"] = (
                    (r.get("completed_trades") or 0) - (active.get("completed_trades") or 0))
                r["delisted_sensitivity_gap_net_mean_pct"] = (
                    round(r["net_mean_pct"] - active["net_mean_pct"], 4)
                    if r["net_mean_pct"] is not None and active["net_mean_pct"] is not None else None)
                r["delisted_sensitivity_gap_nav_pct"] = (
                    round(r["nav_total_return_pct"] - active["nav_total_return_pct"], 4)
                    if r["nav_total_return_pct"] is not None
                    and active["nav_total_return_pct"] is not None else None)
                r["delisted_sensitivity_gap_daily_eq_pct"] = (
                    round(r["daily_eq_net_mean_pct"] - active["daily_eq_net_mean_pct"], 4)
                    if r["daily_eq_net_mean_pct"] is not None
                    and active["daily_eq_net_mean_pct"] is not None else None)
        elif vk.endswith("_price_only_active"):
            all_key = vk[:-len("_active")] + "_all"
            r["paired_all_variant_key"] = all_key if (all_key,) + key_tail in index else None


def _attach_survivorship_peers(rows, funnel_summary):
    """Attach price_only_all peer columns and implicit-survivorship warnings."""
    peer_index = {}
    for r in rows:
        key = (r["strategy"], r["window"], r["cost_scenario"], r["regime"],
               r["capacity"], r["variant_key"])
        peer_index[key] = r
    for r in rows:
        strategy = r.get("strategy")
        scope = r.get("scope")
        if strategy not in ("XG1", "XG2", "XG4"):
            continue
        key = (strategy, r["window"], r["cost_scenario"], r["regime"],
               r["capacity"], f"{strategy}_price_only_all")
        peer = peer_index.get(key)
        if peer is not None:
            r["peer_price_only_all_variant_key"] = peer["variant_key"]
            r["peer_price_only_all_signals"] = peer.get("signals")
            r["peer_price_only_all_completed_trades"] = peer.get("completed_trades")
            r["peer_price_only_all_net_mean_pct"] = peer.get("net_mean_pct")
            r["peer_price_only_all_nav_total_return_pct"] = peer.get("nav_total_return_pct")
            if r.get("nav_total_return_pct") is not None and peer.get("nav_total_return_pct") is not None:
                r["peer_gap_nav_total_return_pct"] = round(
                    float(r["nav_total_return_pct"]) - float(peer["nav_total_return_pct"]), 4)
        summary = (funnel_summary or {}).get((strategy, scope))
        if summary is not None:
            r["delisted_core_signals"] = summary["core_delisted_signals"]
            r["delisted_retained_signals"] = summary["final_delisted_signals"]
            r["delisted_filter_retention_pct"] = summary["delisted_retention_pct"]
            r["active_filter_retention_pct"] = summary["active_retention_pct"]
            r["implicit_survivorship_warning"] = summary["implicit_survivorship_warning"]
            r["implicit_survivorship_note"] = summary["implicit_survivorship_note"]


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    cols = list(rows[0].keys())
    for r in rows[1:]:
        for k in r:
            if k not in cols:
                cols.append(k)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def signal_count_rows(signals):
    counts = {}
    for rec in signals:
        key = rec["variant_key"]
        item = counts.setdefault(key, dict(
            variant_key=key, strategy=rec["strategy"], scope=rec["scope"],
            variant=rec["variant"], signals=0, signal_days=set()))
        item["signals"] += 1
        item["signal_days"].add(int(rec["signal_date"]))
    out = []
    for item in counts.values():
        item = dict(item)
        item["signal_days"] = len(item["signal_days"])
        out.append(item)
    out.sort(key=lambda x: x["variant_key"])
    return out
