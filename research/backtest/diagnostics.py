"""Diagnostics: XG3 fixed sample, XG4 sub-triggers, retirements, multiple testing (R6)."""
import csv
from datetime import datetime
import math
import re
import sys

import numpy as np

from .config import REPO_ROOT, portfolio_settings
from .metrics import (COMPLETED_STATUSES, aggregate_group, apply_bench_cost,
                      multiple_testing_rows, stratum_stats, survivorship_stats)
from .portfolio import run_portfolio
from .signals import VARIANT_META
from .walkforward import filter_window_signals

_MAINBOARD_DIR = REPO_ROOT / "research" / "weekly" / "screen" / "mainboard"
if str(_MAINBOARD_DIR) not in sys.path:
    sys.path.insert(0, str(_MAINBOARD_DIR))


def load_xg3_sample(config: dict) -> list[dict]:
    """Load a non-empty, ranked mainboard sample or raise ValueError.

    Dates must be real YYYYMMDD dates no later than asof; both symbols and
    positive integer ranks are unique. CSV syntax and row widths are checked.
    """
    try:
        settings = config["xg3_fixed_sample"]
        signal_date = settings["signal_date"]
        asof = config["asof"]
        for value in (signal_date, asof):
            if isinstance(value, bool) or not re.fullmatch(r"[0-9]{8}", str(value)):
                raise ValueError("XG3 dates must use YYYYMMDD")
            datetime.strptime(str(value), "%Y%m%d")
        if int(signal_date) > int(asof):
            raise ValueError("XG3 signal_date must be <= asof")
        if int(signal_date) < int(config.get("lookback_start", 0)):
            raise ValueError("XG3 signal_date must be >= lookback_start")
        rel = settings["relative_csv"]
        if not isinstance(rel, str) or not rel.strip():
            raise ValueError("XG3 relative_csv must be a non-empty path")
        path = REPO_ROOT / rel
        rows = []
        symbols, ranks = set(), set()
        with path.open(encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh, strict=True)
            fields = reader.fieldnames
            if (not fields or not {"symbol", "rank"}.issubset(fields)
                    or len(fields) != len(set(fields))):
                raise ValueError("XG3 CSV requires unique symbol and rank columns")
            for row in reader:
                if None in row or any(value is None for value in row.values()):
                    raise ValueError("XG3 CSV has an invalid row width")
                sym, rank_text = row["symbol"], row["rank"]
                if not re.fullmatch(r"(?:sh60[0-9]{4}|sz00[0-9]{4})", sym):
                    raise ValueError("XG3 symbol must be a Shanghai/Shenzhen mainboard symbol")
                if not re.fullmatch(r"[1-9][0-9]*", rank_text):
                    raise ValueError("XG3 rank must be a positive integer")
                rank = int(rank_text)
                if sym in symbols or rank in ranks:
                    raise ValueError("XG3 symbols and ranks must be unique")
                symbols.add(sym)
                ranks.add(rank)
                rows.append(dict(
                    strategy="XG3", scope="mainboard", variant="fixed_20261218",
                    variant_key="XG3_fixed_20261218", kind="fixed_real_list",
                    signal_date=int(signal_date), symbol=sym, priority=rank,
                    is_active=True, is_st_current=False, has_holder=True,
                    board="SH_MAIN" if sym.startswith("sh") else "SZ_MAIN"))
        if not rows:
            raise ValueError("XG3 CSV sample must not be empty")
        return rows
    except (OSError, UnicodeError, csv.Error, KeyError, TypeError) as exc:
        raise ValueError(f"invalid XG3 fixed sample: {exc}") from exc


def _xg3_benchmarks(index_bars, index_close, calendar, sig_date, entry_day,
                    exit_day, cost):
    """Aligned open-to-close benchmark plus prev-close-to-close comparison."""
    holding_days = [int(d) for d in calendar if int(entry_day) <= int(d) <= int(exit_day)]
    dates = [int(sig_date)] + holding_days
    daily = {int(sig_date): 0.0}
    prev_close = index_close.get(int(sig_date))
    for i, d in enumerate(holding_days):
        bar = index_bars.get(int(d))
        close = bar["close"] if bar else index_close.get(int(d))
        if close is None:
            continue
        if i == 0:
            open_px = bar.get("open") if bar else None
            base = open_px if open_px and open_px > 0 else prev_close
        else:
            base = prev_close
        if base and base > 0:
            daily[int(d)] = float(close / base - 1.0)
        prev_close = close
    nav = {}
    cur = 1.0
    for d in dates:
        cur *= (1.0 + daily.get(d, 0.0))
        nav[d] = cur
    arr = np.array([nav[d] for d in dates], dtype=float)
    peak = np.maximum.accumulate(arr)
    aligned = dict(daily_returns=daily, nav=nav,
                   total_return_pct=float((arr[-1] - 1.0) * 100.0),
                   maxdd_pct=float(np.min(arr / peak - 1.0) * 100.0),
                   rule="entry_open_to_exit_close_aligned")
    daily_prev = {int(sig_date): 0.0}
    prev_close = index_close.get(int(sig_date))
    for d in holding_days:
        close = index_close.get(int(d))
        if close is None or prev_close is None:
            continue
        daily_prev[int(d)] = float(close / prev_close - 1.0)
        prev_close = close
    nav_prev = {}
    cur = 1.0
    for d in dates:
        cur *= (1.0 + daily_prev.get(d, 0.0))
        nav_prev[d] = cur
    arr_prev = np.array([nav_prev[d] for d in dates], dtype=float)
    peak_prev = np.maximum.accumulate(arr_prev)
    prev_cc = dict(daily_returns=daily_prev, nav=nav_prev,
                   total_return_pct=float((arr_prev[-1] - 1.0) * 100.0),
                   maxdd_pct=float(np.min(arr_prev / peak_prev - 1.0) * 100.0),
                   rule="prev_close_to_close_comparison")
    return aligned, prev_cc


def evaluate_xg3_fixed(scan, config):
    sample = load_xg3_sample(config)
    stock_map = scan["stock_map"]
    calendar = scan["calendar"]
    index_close = scan["index_close"]
    index_bars = scan.get("index_bars", {})
    asof = int(config["asof"])
    sig_date = int(config["xg3_fixed_sample"]["signal_date"])
    portfolio_cfg = portfolio_settings(config)
    recovery = float(config.get("delisting_recovery_rate", 1.0))
    if sig_date not in calendar:
        raise ValueError("XG3 signal_date is absent from the scan calendar")
    sig_pos = calendar.index(sig_date)
    entry_day = int(calendar[sig_pos + 1]) if 0 <= sig_pos + 1 < len(calendar) else None
    planned_exit = (int(calendar[sig_pos + int(config["xg3_holding_days"])])
                    if 0 <= sig_pos + int(config["xg3_holding_days"]) < len(calendar) else None)
    rows = []
    for tp in (None, 10.0):
        for cname, cost in config["cost_scenarios"].items():
            trades, nav_rows = run_portfolio(
                sample, stock_map, calendar, sig_date, asof, cost,
                capacity=50, holding_days=int(config["xg3_holding_days"]),
                take_profit_pct=tp, delisting_recovery_rate=recovery, **portfolio_cfg)
            completed_exits = [int(t["exit_date"]) for t in trades
                               if t.get("status") in COMPLETED_STATUSES and t.get("exit_date") is not None]
            pending = [t for t in trades if t.get("status") == "待退出"]
            actual_exit = (max(completed_exits) if completed_exits else planned_exit)
            if pending:
                actual_exit = asof
            if actual_exit is None:
                actual_exit = asof
            nav_eval = [r for r in nav_rows if int(r["date"]) <= int(actual_exit)]
            if not nav_eval and nav_rows:
                nav_eval = nav_rows[:1]
            aligned, prev_cc = _xg3_benchmarks(
                index_bars, index_close, calendar, sig_date,
                entry_day or sig_date, actual_exit, cost)
            bench_aligned_cost = apply_bench_cost(aligned, cost)
            bench_prev_cost = apply_bench_cost(prev_cc, cost)
            agg = aggregate_group(
                trades, nav_eval, bench_aligned_cost, 50,
                risk_free=config.get("risk_free_rate", 0.0),
                annualization=config.get("annualization", 252),
                bootstrap_cfg=config.get("bootstrap", {}),
                enforce_insufficient=True, holding_days=int(config["xg3_holding_days"]))
            excluded = [int(d) for d in calendar
                        if int(actual_exit) < int(d) <= asof]
            excess_prev = (round(agg["nav_total_return_pct"] - bench_prev_cost["total_return_pct"], 4)
                           if agg["nav_total_return_pct"] is not None
                           and bench_prev_cost["total_return_pct"] is not None else None)
            rows.append(dict(
                sample="xg3_20261218_fixed", take_profit_pct=tp or 0,
                cost_scenario=cname, capacity=50, signal_date=sig_date,
                benchmark_entry_date=entry_day, benchmark_exit_date=int(actual_exit),
                benchmark_open_to_close_gross_pct=round(aligned["total_return_pct"], 4),
                benchmark_prev_close_to_close_gross_pct=round(prev_cc["total_return_pct"], 4),
                benchmark_prev_close_to_close_excess_pct=excess_prev,
                benchmark_excluded_post_exit_days=",".join(str(d) for d in excluded),
                holding_period_sessions=int(len([d for d in calendar
                                                 if entry_day and entry_day <= int(d) <= int(actual_exit)])),
                allocation_mode=portfolio_cfg["allocation_mode"],
                lot_size=portfolio_cfg.get("lot_size"),
                **agg))
    # Strategy.py limit_runs / ma_stats static checks on the fixed sample
    import strategy as mainboard_strategy
    ma_ok = ma_total = limit_flagged = 0
    events_used = 0
    symbols_with_events = 0
    for rec in sample:
        sd = stock_map.get(rec["symbol"])
        if sd is None:
            continue
        upto = sd.last_index_before_or_on(sig_date)
        if upto < 0:
            continue
        closes = list(sd.close_adj[max(0, upto - 499):upto + 1])
        if len(closes) >= 60:
            ma_total += 1
            if mainboard_strategy.ma_stats(closes)["ok"]:
                ma_ok += 1
        raw_rows = [dict(date=int(sd.dates[i]), cr=int(sd.close_raw[i]), hr=int(sd.high_raw[i]))
                    for i in range(max(0, upto - 219), upto + 1)]
        events = [(int(ev_date), float(factor), float(cash))
                  for ev_date, factor, cash in (getattr(sd, "adjust_events", ()) or ())]
        if events:
            symbols_with_events += 1
            events_used += len(events)
        if raw_rows:
            if mainboard_strategy.limit_runs(raw_rows, events=events):
                limit_flagged += 1
    checks = dict(
        sample_symbols=len(sample),
        ma_stats_evaluated=ma_total,
        ma_stats_ok=ma_ok,
        limit_runs_flagged=limit_flagged,
        limit_runs_events_source="stock.adjust_events (read-only adjust_events table)",
        limit_runs_events_passed=True,
        limit_runs_events_symbols=symbols_with_events,
        limit_runs_events_total=events_used,
        benchmark_window_rule="entry_open_to_exit_close_aligned (20261221 open -> 20261223 close); excluded 20261224,20261225",
        entry_day=entry_day, planned_exit_day=planned_exit,
        note=("仅 1 期真实固定名单（20261218），insufficient_sample，仅作描述性事实，"
              "禁止外推或输出置信区间/p值结论；A 类日周双向上+缠论/波浪"
              "复选需要外部 chan_core 且缺历史官方两融/逐日ST，R6 不执行多期代理重放。"
              "limit_runs 静态检查已传入只读 adjust_events 除权事件（按日期与参考价判定涨停）。"),
    )
    return rows, checks


def xg4_subtrigger_diagnostics(scan, config, rows):
    """XG4 sub-trigger amount percentile, next-day gap/limit-up rejection and
    negative-period attribution (aggregate only, no symbols)."""
    signals = scan["signals"]
    stock_map = scan["stock_map"]
    calendar = scan["calendar"]
    cal_pos = {int(d): i for i, d in enumerate(calendar)}
    variants = ("XG4_S_HALVE", "XG4_S_DROP2", "XG4_S_GAPUP")
    _label_map = {"full_2016_2026": "full_2016_2026",
                  "train_2016_2020": "2016_2020", "valid_2021_2023": "2021_2023",
                  "test_2024_2026": "2024_2026"}
    _wins = (config or {}).get("windows") if isinstance(config, dict) else None
    if _wins:
        period_specs = [(_label_map.get(wname, wname), int(span[0]), int(span[1]), wname)
                        for wname, span in _wins.items()]
    else:
        period_specs = [
            ("2016_2020", 20160101, 20201231, "train_2016_2020"),
            ("2021_2023", 20210101, 20231231, "valid_2021_2023"),
            ("2024_2026", 20240101, 20261228, "test_2024_2026"),
            ("full_2016_2026", 20160101, 20261228, "full_2016_2026"),
        ]
    detail = {v: [] for v in variants}
    from .portfolio import limit_price_cents
    for rec in signals:
        v = rec.get("variant_key")
        if v not in detail:
            continue
        sd = stock_map.get(rec["symbol"])
        if sd is None:
            continue
        day = int(rec["signal_date"])
        idx = sd.index(day)
        if idx < 0:
            continue
        amt = float(sd.amount[idx])
        lo = max(0, idx - 249)
        window_amt = np.asarray(sd.amount[lo:idx + 1], dtype=float)
        pctile = float(np.mean(window_amt <= amt)) if len(window_amt) else None
        pos = cal_pos.get(day)
        entry_day = int(calendar[pos + 1]) if pos is not None and pos + 1 < len(calendar) else None
        gap = None
        high_open = gap_ge2 = gap_ge5 = False
        limit_up_reject = suspension = False
        if entry_day is not None:
            eidx = sd.index(entry_day)
            if eidx < 0:
                suspension = True
            else:
                prev_close_adj = float(sd.close_adj[idx])
                open_adj = float(sd.open_adj[eidx])
                if prev_close_adj > 0:
                    gap = open_adj / prev_close_adj - 1.0
                    high_open = gap > 0.0
                    gap_ge2 = gap >= 0.02
                    gap_ge5 = gap >= 0.05
                lim_up = limit_price_cents(int(sd.ref_raw[eidx]), sd.limit_pct[eidx], up=True)
                limit_up_reject = bool(lim_up is not None and int(sd.open_raw[eidx]) >= lim_up)
        detail[v].append(dict(
            signal_date=day, amount_yi=amt / 1e8, amount_pctile_250d=pctile,
            gap=gap, high_open=high_open, gap_ge2=gap_ge2, gap_ge5=gap_ge5,
            limit_up_reject=limit_up_reject, suspension=suspension,
        ))

    row_index = {}
    for r in rows:
        if r.get("regime") == "all" and r.get("cost_scenario") == "baseline":
            row_index[(r["variant_key"], r["window"])] = r

    out = []
    for v in variants:
        items = detail[v]
        for pname, pstart, pend, src_window in period_specs:
            sub = [x for x in items if pstart <= x["signal_date"] <= pend]
            amts = np.array([x["amount_yi"] for x in sub], dtype=float)
            pcts = np.array([x["amount_pctile_250d"] for x in sub if x["amount_pctile_250d"] is not None], dtype=float)
            gaps = np.array([x["gap"] for x in sub if x["gap"] is not None], dtype=float)
            n = len(sub)

            def share(count):
                return round(count / n, 6) if n else None

            def q(arr, qq):
                return round(float(np.quantile(arr, qq)), 4) if len(arr) else None

            att_row = row_index.get((v, src_window))
            out.append(dict(
                variant_key=v, period=pname,
                signals=n,
                signal_days=len({x["signal_date"] for x in sub}),
                amount_yi_p25=q(amts, 0.25), amount_yi_median=q(amts, 0.50),
                amount_yi_p75=q(amts, 0.75),
                amount_pctile_250d_median=q(pcts, 0.50),
                next_day_observable=len(gaps),
                next_day_gap_median_pct=round(float(np.median(gaps) * 100.0), 4) if len(gaps) else None,
                next_day_gap_positive_share=share(sum(1 for x in sub if x["high_open"])),
                next_day_gap_ge2_share=share(sum(1 for x in sub if x["gap_ge2"])),
                next_day_gap_ge5_share=share(sum(1 for x in sub if x["gap_ge5"])),
                next_day_limit_up_reject_count=sum(1 for x in sub if x["limit_up_reject"]),
                next_day_limit_up_reject_share=share(sum(1 for x in sub if x["limit_up_reject"])),
                next_day_suspension_count=sum(1 for x in sub if x["suspension"]),
                attribution_window=att_row.get("window") if att_row else None,
                attribution_signals=att_row.get("signals") if att_row else None,
                attribution_completed=att_row.get("completed_trades") if att_row else None,
                attribution_net_mean_pct=att_row.get("net_mean_pct") if att_row else None,
                attribution_gross_mean_pct=att_row.get("gross_mean_pct") if att_row else None,
                attribution_cost_drag_mean_pct=att_row.get("cost_drag_mean_pct") if att_row else None,
                attribution_nav_total_return_pct=att_row.get("nav_total_return_pct") if att_row else None,
                attribution_unfilled_reasons=att_row.get("unfilled_reasons") if att_row else None,
                attribution_low_sample=att_row.get("low_sample") if att_row else None,
            ))
    return out


# ---------------------------------------------------------------------------
# R6-B4: delisted-stock / fundamental-missing filter attrition funnel
# ---------------------------------------------------------------------------
_STAGE_LABELS = [
    ("price_core", "纯价量核心信号全集(AMOUNT/VOL/NO_CRS/策略触发)"),
    ("board", "板块过滤(legacy 非北交 / mainboard 沪深主板)"),
    ("cap_yi", "流通市值过滤(legacy 15-500亿 / mainboard 0-300亿)"),
    ("f242_holders", "股东户数 f242 过滤(legacy <=15万缺失放行 / mainboard <=10万缺失排除)"),
    ("f239_f264_top_ok", "十大流通股东 f239/f264 过滤(仅 XG4 TOP_OK; 其余不适用)"),
]


def accumulate_filter_funnel(scan, config):
    """Compute funnel counters from scan-level per-stock stage masks."""
    raw = scan.get("filter_funnel_raw") or {}
    asof = int(config["asof"])
    start = int(config.get("start_date", 20160101))
    out_rows = []
    summary = {}
    for key in sorted(raw.keys()):
        strategy, scope = key
        rec = raw[key]
        active_counts = list(rec.get("active") or [0] * len(_STAGE_LABELS))
        delisted_counts = list(rec.get("delisted") or [0] * len(_STAGE_LABELS))
        core_active = int(active_counts[0])
        core_delisted = int(delisted_counts[0])
        top_applied = bool(rec.get("top_ok_applied"))
        final_active = int(active_counts[-1])
        final_delisted = int(delisted_counts[-1])
        act_ret = (final_active / core_active) if core_active > 0 else None
        del_ret = (final_delisted / core_delisted) if core_delisted > 0 else None
        warn = bool(del_ret is not None and del_ret < 0.10)
        if core_delisted == 0:
            warn_text = "无退市股核心信号样本，无法据此外推"
        elif warn:
            warn_text = (f"隐性幸存者偏差警示: {strategy}_{scope} 退市股核心信号 "
                         f"{core_delisted} 条仅保留 {final_delisted} 条 "
                         f"({del_ret * 100:.2f}% < 10%)，基本面过滤结构性剔除退市股；"
                         f"不得将本变体收益与 {strategy}_price_only_all 的 0% 幸存者差混读")
        else:
            warn_text = (f"退市股核心信号保留率 {del_ret * 100:.2f}% (>= 10%)"
                         if del_ret is not None else "")
        summary[(strategy, scope)] = dict(
            strategy=strategy, scope=scope,
            core_active_signals=int(core_active),
            core_delisted_signals=int(core_delisted),
            final_active_signals=int(final_active),
            final_delisted_signals=int(final_delisted),
            active_retention_pct=(round(act_ret * 100.0, 4) if act_ret is not None else None),
            delisted_retention_pct=(round(del_ret * 100.0, 4) if del_ret is not None else None),
            delisted_retention_ratio=(round(del_ret, 6) if del_ret is not None else None),
            implicit_survivorship_warning=warn,
            implicit_survivorship_note=warn_text,
            top_ok_applied=top_applied,
            window_start=start, window_end=asof,
        )
        for order, (stage, rule) in enumerate(_STAGE_LABELS):
            a_rem = int(active_counts[order])
            d_rem = int(delisted_counts[order])
            a_prev = int(active_counts[order - 1]) if order > 0 else a_rem
            d_prev = int(delisted_counts[order - 1]) if order > 0 else d_rem
            applied = True
            if stage == "f239_f264_top_ok" and not top_applied:
                applied = False
            out_rows.append(dict(
                strategy=strategy, scope=scope, stage_order=order, stage=stage,
                stage_applied=applied, stage_rule=rule,
                active_signals_remaining=a_rem, delisted_signals_remaining=d_rem,
                active_signals_removed=max(0, a_prev - a_rem),
                delisted_signals_removed=max(0, d_prev - d_rem),
                active_removed_pct_of_prev_stage=(round((a_prev - a_rem) / a_prev * 100.0, 4)
                                                   if order > 0 and a_prev > 0 else 0.0),
                delisted_removed_pct_of_prev_stage=(round((d_prev - d_rem) / d_prev * 100.0, 4)
                                                     if order > 0 and d_prev > 0 else 0.0),
                active_retention_pct_of_core=(round(a_rem / core_active * 100.0, 4)
                                              if core_active > 0 else None),
                delisted_retention_pct_of_core=(round(d_rem / core_delisted * 100.0, 4)
                                                if core_delisted > 0 else None),
                delisted_removed_pct_of_core=(round((core_delisted - d_rem) / core_delisted * 100.0, 4)
                                              if core_delisted > 0 else None),
                implicit_survivorship_warning=warn,
                warning_text=warn_text,
            ))
    return out_rows, summary


# ---------------------------------------------------------------------------
# R6-B5 / A4 / A5: XG3 breakdown, delisting recovery, real capital scenarios
# ---------------------------------------------------------------------------
def _breakdown_row(tr, i, capital, lot_size, min_commission):
    shares = tr.get("entry_shares")
    integer_shares = None
    if shares is not None:
        integer_shares = bool(abs(float(shares) - round(float(shares))) < 1e-9)
    return dict(
        account_mode="real_account_lot100_mincomm5",
        capital_yuan=float(capital), capacity=50,
        lot_size=int(lot_size), min_commission_yuan=float(min_commission),
        trade_seq=f"XG3-{i:03d}",
        status=tr.get("status"), reason=tr.get("reason"),
        entry_date=tr.get("entry_date"), exit_date=tr.get("exit_date"),
        entry_price_raw=tr.get("entry_price_raw"),
        exit_price_raw=tr.get("exit_price_raw"),
        entry_exec_price_raw=tr.get("entry_exec_price_raw"),
        exit_exec_price_raw=tr.get("exit_exec_price_raw"),
        entry_shares=shares, entry_lots=tr.get("entry_lots"),
        entry_shares_integer=integer_shares,
        slot_budget=tr.get("slot_budget"),
        slot_allocation_target=tr.get("slot_allocation_target"),
        buy_commission_yuan=tr.get("buy_commission_yuan"),
        buy_transfer_fee_yuan=tr.get("buy_transfer_fee_yuan"),
        buy_stamp_duty_yuan=tr.get("buy_stamp_duty_yuan"),
        buy_slippage_yuan=tr.get("buy_slippage_yuan"),
        buy_fee_yuan=tr.get("buy_fee_yuan"),
        sell_commission_yuan=tr.get("sell_commission_yuan"),
        sell_transfer_fee_yuan=tr.get("sell_transfer_fee_yuan"),
        sell_stamp_duty_yuan=tr.get("sell_stamp_duty_yuan"),
        sell_slippage_yuan=tr.get("sell_slippage_yuan"),
        sell_fee_yuan=tr.get("sell_fee_yuan"),
        sell_fee_pending_yuan=tr.get("sell_fee_pending_yuan"),
        dividends_yuan=tr.get("dividends_yuan"),
        rights_paid_yuan=tr.get("rights_paid_yuan"),
        net_return_pct=tr.get("net_return_pct"),
        pending_mtm_pct=tr.get("pending_mtm_pct"),
        net_mtm_pct=(tr.get("pending_mtm_pct") if tr.get("status") == "待退出"
                     else tr.get("net_return_pct")),
        buy_reconcile_residual=tr.get("reconcile_buy_residual"),
        sell_reconcile_residual=tr.get("reconcile_sell_residual"),
        limit_rule_id=tr.get("limit_rule_id"),
        limit_rule_status=tr.get("limit_rule_status"),
    )


def xg3_trade_breakdown(scan, config, sample=None):
    """XG3 fixed-sample per-trade cost breakdown on the real account basis.

    R6: every row uses 100-share lots and a 5-yuan minimum commission at the
    configured capital scales (100k / 500k / 2m yuan), so fractional shares
    and sub-5-yuan commissions no longer appear in this file.
    """
    sample = sample if sample is not None else load_xg3_sample(config)
    if not sample:
        return []
    rcs = config.get("real_capital_scenarios", {}) or {}
    capitals = rcs.get("capitals_yuan", [100000, 500000, 2000000])
    lot_size = int(rcs.get("lot_size", 100))
    min_comm = float(rcs.get("min_commission_yuan", 5.0))
    capacity = int(rcs.get("xg3_capacity", 50))
    cost_scenarios = config["cost_scenarios"]
    base_cost = cost_scenarios.get("baseline", next(iter(cost_scenarios.values())))
    sig_date = int(config["xg3_fixed_sample"]["signal_date"])
    limit_mode = str(config.get("limit_policy", "optimistic"))
    recovery = float(config.get("delisting_recovery_rate", 1.0))
    out = []
    for capital in capitals:
        trades, _ = run_portfolio(
            sample, scan["stock_map"], scan["calendar"], sig_date, int(config["asof"]),
            base_cost, capacity=capacity, holding_days=int(config["xg3_holding_days"]),
            initial_capital=float(capital), min_commission_yuan=min_comm,
            limit_policy_mode=limit_mode, lot_size=lot_size,
            delisting_recovery_rate=recovery)
        for i, tr in enumerate(trades, 1):
            out.append(_breakdown_row(tr, i, capital, lot_size, min_comm))
    return out


def xg3_capital_scenarios(scan, config, sample=None):
    """XG3 fixed sample across real account capital scales and TP variants."""
    sample = sample if sample is not None else load_xg3_sample(config)
    if not sample:
        return []
    rcs = config.get("real_capital_scenarios", {}) or {}
    capitals = rcs.get("capitals_yuan", [100000, 500000, 2000000])
    lot_size = int(rcs.get("lot_size", 100))
    min_comm = float(rcs.get("min_commission_yuan", 5.0))
    capacity = int(rcs.get("xg3_capacity", 50))
    cost_scenarios = config["cost_scenarios"]
    base_cost = cost_scenarios.get("baseline", next(iter(cost_scenarios.values())))
    sig_date = int(config["xg3_fixed_sample"]["signal_date"])
    limit_mode = str(config.get("limit_policy", "optimistic"))
    recovery = float(config.get("delisting_recovery_rate", 1.0))
    rows = []
    for tp in (None, 10.0):
        for capital in capitals:
            trades, nav = run_portfolio(
                sample, scan["stock_map"], scan["calendar"], sig_date, int(config["asof"]),
                base_cost, capacity=capacity, holding_days=int(config["xg3_holding_days"]),
                take_profit_pct=tp, initial_capital=float(capital),
                min_commission_yuan=min_comm, limit_policy_mode=limit_mode,
                lot_size=lot_size, delisting_recovery_rate=recovery)
            agg = aggregate_group(
                trades, nav, dict(total_return_pct=0.0, daily_returns={}), capacity,
                risk_free=config.get("risk_free_rate", 0.0),
                annualization=config.get("annualization", 252),
                bootstrap_cfg=config.get("bootstrap", {}),
                enforce_insufficient=True, holding_days=int(config["xg3_holding_days"]))
            filled_trades = [t for t in trades if t.get("entry_date") is not None]
            fractional = any(
                t.get("entry_shares") is not None
                and abs(float(t["entry_shares"]) - round(float(t["entry_shares"]))) > 1e-9
                for t in filled_trades)
            rows.append(dict(
                sample="xg3_20261218_fixed", account_mode="real_account_lot100_mincomm5",
                capital_yuan=float(capital), take_profit_pct=tp or 0,
                cost_scenario="baseline", capacity=capacity,
                lot_size=lot_size, min_commission_yuan=min_comm,
                signal_date=sig_date, integer_lot_only=not fractional,
                **stratum_stats(trades), **survivorship_stats(trades), **agg,
            ))
    return rows


def min_commission_rows(xg3_capital_rows, config):
    """Compact per-capital summary of the real-account XG3 scenarios."""
    out = []
    for r in xg3_capital_rows:
        if float(r.get("take_profit_pct") or 0.0) != 0.0:
            continue
        out.append(dict(
            portfolio_capital_yuan=r.get("capital_yuan"),
            basket_size=int(r.get("capacity", 50)),
            lot_size=int(r.get("lot_size", 100)),
            minimum_commission_yuan=float(r.get("min_commission_yuan", 5.0)),
            signals=r.get("signals"), filled=r.get("filled"),
            unfilled=r.get("unfilled"), unfilled_reasons=r.get("unfilled_reasons"),
            completed_trades=r.get("completed_trades"),
            net_mean_pct=r.get("net_mean_pct"),
            nav_total_return_pct=r.get("nav_total_return_pct"),
            integer_lot_only=r.get("integer_lot_only"),
            minimum_commission_binds=bool(
                r.get("completed_trades") and
                float(r.get("cost_buy_commission_total") or 0.0) / max(1, r.get("completed_trades")) >= 4.999),
        ))
    return out


def real_capital_scenarios(scan, config, summary_rows=None):
    """Main baseline variants at 100k / 500k / 2m yuan with 100-share lots."""
    rcs = config.get("real_capital_scenarios", {}) or {}
    capitals = rcs.get("capitals_yuan", [100000, 500000, 2000000])
    lot_size = int(rcs.get("lot_size", 100))
    min_comm = float(rcs.get("min_commission_yuan", 5.0))
    capacity = int(rcs.get("capacity", config.get("default_capacity", 5)))
    variants = rcs.get("variants", [])
    signals = scan["signals"]
    stock_map = scan["stock_map"]
    calendar = scan["calendar"]
    cost_scenarios = config["cost_scenarios"]
    base_name = "baseline" if "baseline" in cost_scenarios else next(iter(cost_scenarios))
    cost = cost_scenarios[base_name]
    windows = config.get("windows") or {}
    wname = config.get("capacity_window", "full_2016_2026")
    if wname not in windows:
        wname = next(iter(windows), None)
    if wname is None:
        return []
    wstart, wend = windows[wname]
    holding = int(config["holding_days"])
    max_defer = int(config.get("max_defer_days", 0))
    limit_mode = str(config.get("limit_policy", "optimistic"))
    recovery = float(config.get("delisting_recovery_rate", 1.0))
    by_variant = {}
    for rec in signals:
        by_variant.setdefault(rec["variant_key"], []).append(rec)
    norm_index = {}
    for r in summary_rows or []:
        if (r.get("window") == wname and r.get("cost_scenario") == base_name
                and r.get("regime") == "all"):
            norm_index[r.get("variant_key")] = r
    rows = []
    for vkey in variants:
        recs = by_variant.get(vkey, [])
        meta = VARIANT_META.get(vkey, ("XG", "legacy", vkey, "baseline"))
        filtered, purge_info = filter_window_signals(
            recs, wname, wstart, wend, calendar, holding,
            config["purge_days"], config["embargo_days"], max_defer_days=max_defer)
        if not filtered:
            continue
        eval_start = int(purge_info.get("eval_start", wstart))
        norm = norm_index.get(vkey, {})
        for capital in capitals:
            trades, nav = run_portfolio(
                filtered, stock_map, calendar, eval_start, wend, cost,
                capacity=capacity, holding_days=holding,
                initial_capital=float(capital), min_commission_yuan=min_comm,
                limit_policy_mode=limit_mode, lot_size=lot_size,
                delisting_recovery_rate=recovery)
            agg = aggregate_group(
                trades, nav, dict(total_return_pct=0.0, daily_returns={}), capacity,
                risk_free=config.get("risk_free_rate", 0.0),
                annualization=config.get("annualization", 252),
                bootstrap_cfg=config.get("bootstrap", {}),
                enforce_insufficient=True, holding_days=holding)
            filled_trades = [t for t in trades if t.get("entry_date") is not None]
            fractional = any(
                t.get("entry_shares") is not None
                and abs(float(t["entry_shares"]) - round(float(t["entry_shares"]))) > 1e-9
                for t in filled_trades)
            lot_rejects = sum(1 for t in trades if t.get("status") == "未买入"
                              and t.get("reason") == "insufficient_cash_min_lot")
            rows.append(dict(
                account_mode="real_account_lot100_mincomm5",
                variant_key=vkey, strategy=meta[0], scope=meta[1], variant=meta[2],
                window=wname, cost_scenario=base_name, capacity=capacity,
                capital_yuan=float(capital), lot_size=lot_size,
                min_commission_yuan=min_comm, integer_lot_only=not fractional,
                lot_rejections=lot_rejects,
                normalized_net_mean_pct=norm.get("net_mean_pct"),
                normalized_nav_total_return_pct=norm.get("nav_total_return_pct"),
                normalized_sharpe=norm.get("sharpe"),
                **stratum_stats(trades), **survivorship_stats(trades), **agg,
            ))
    return rows


def delisting_recovery_sensitivity(scan, config):
    """Delisting recovery-rate sensitivity for price_only_all and baselines."""
    rates = list(config.get("delisting_recovery_rates", [1.0, 0.5, 0.0]))
    variants = ["XG1_price_only_all", "XG2_price_only_all", "XG4_price_only_all",
                "XG1_legacy", "XG2_legacy", "XG4_legacy"]
    signals = scan["signals"]
    stock_map = scan["stock_map"]
    calendar = scan["calendar"]
    cost_scenarios = config["cost_scenarios"]
    base_name = "baseline" if "baseline" in cost_scenarios else next(iter(cost_scenarios))
    cost = cost_scenarios[base_name]
    windows = config.get("windows") or {}
    wname = config.get("capacity_window", "full_2016_2026")
    if wname not in windows:
        wname = next(iter(windows), None)
    if wname is None:
        return []
    wstart, wend = windows[wname]
    holding = int(config["holding_days"])
    capacity = int(config.get("default_capacity", 5))
    limit_mode = str(config.get("limit_policy", "optimistic"))
    max_defer = int(config.get("max_defer_days", 0))
    portfolio_cfg = portfolio_settings(config)
    portfolio_cfg.pop("lot_size", None)
    by_variant = {}
    for rec in signals:
        by_variant.setdefault(rec["variant_key"], []).append(rec)
    rows = []
    for vkey in variants:
        recs = by_variant.get(vkey, [])
        meta = VARIANT_META.get(vkey, ("XG", "legacy", vkey, "baseline"))
        filtered, purge_info = filter_window_signals(
            recs, wname, wstart, wend, calendar, holding,
            config["purge_days"], config["embargo_days"], max_defer_days=max_defer)
        if not filtered:
            continue
        eval_start = int(purge_info.get("eval_start", wstart))
        for rate in rates:
            trades, nav = run_portfolio(
                filtered, stock_map, calendar, eval_start, wend, cost,
                capacity=capacity, holding_days=holding,
                limit_policy_mode=limit_mode,
                delisting_recovery_rate=float(rate), **portfolio_cfg)
            agg = aggregate_group(
                trades, nav, dict(total_return_pct=0.0, daily_returns={}), capacity,
                risk_free=config.get("risk_free_rate", 0.0),
                annualization=config.get("annualization", 252),
                bootstrap_cfg=config.get("bootstrap", {}),
                enforce_insufficient=True, holding_days=holding)
            rows.append(dict(
                variant_key=vkey, strategy=meta[0], scope=meta[1],
                window=wname, cost_scenario=base_name,
                delisting_recovery_rate=float(rate),
                delisting_forced_exits=agg.get("delisting_forced_exits"),
                delisted_completed=agg.get("delisted_completed"),
                delisted_net_mean_pct=agg.get("delisted_net_mean_pct"),
                net_mean_pct=agg.get("net_mean_pct"),
                nav_total_return_pct=agg.get("nav_total_return_pct"),
                nav_cagr_pct=agg.get("nav_cagr_pct"),
                sharpe=agg.get("sharpe"),
                nav_maxdd_pct=agg.get("nav_maxdd_pct"),
                completed_trades=agg.get("completed_trades"),
                signals=agg.get("signals"),
            ))
    return rows


def multiple_testing_summary(summary_rows, config):
    """Build multiple_testing_summary rows for all pre-registered variants."""
    windows = config.get("windows") or {}
    wname = config.get("capacity_window", "full_2016_2026")
    if wname not in windows:
        wname = next(iter(windows), None)
    cost_scenarios = config.get("cost_scenarios") or {}
    cname = "baseline" if "baseline" in cost_scenarios else next(iter(cost_scenarios), None)
    selected = {}
    for r in summary_rows:
        if (r.get("window") == wname and r.get("cost_scenario") == cname
                and r.get("regime") == "all"):
            selected.setdefault(r.get("variant_key"), r)
    rows = []
    for vkey in sorted(VARIANT_META):
        meta = VARIANT_META[vkey]
        r = selected.get(vkey)
        if r is None:
            rows.append(dict(variant_key=vkey, strategy=meta[0], scope=meta[1],
                             variant=meta[2], window=wname, cost_scenario=cname,
                             regime="all", low_sample=True,
                             statistical_note="variant row not present in summary"))
        else:
            rows.append(r)
    return multiple_testing_rows(rows, n_trials=len(VARIANT_META))


def bootstrap_block_length_sensitivity(scan, config):
    """Compare default PPW block length with fixed L=5 and L=20."""
    from .metrics import (optimal_block_length, regime_map,
                          stationary_bootstrap_ci)
    from .walkforward import simulate_with_boundary_purge
    wf = config.get("walk_forward") or {}
    variants = list(wf.get("variants", []))
    if not variants:
        return []
    windows = config.get("windows") or {}
    wname = config.get("capacity_window", "full_2016_2026")
    if wname not in windows:
        wname = next(iter(windows), None)
    if wname is None:
        return []
    wstart, wend = windows[wname]
    calendar = scan["calendar"]
    eval_days = [int(d) for d in calendar if int(wstart) <= int(d) <= int(wend)]
    if not eval_days:
        return []
    cost_scenarios = config["cost_scenarios"]
    cname = "baseline" if "baseline" in cost_scenarios else next(iter(cost_scenarios))
    cost = cost_scenarios[cname]
    holding = int(config["holding_days"])
    capacity = int(config.get("default_capacity", 5))
    limit_mode = str(config.get("limit_policy", "optimistic"))
    portfolio_cfg = portfolio_settings(config)
    max_defer = int(config.get("max_defer_days", 0))
    bootstrap_cfg = config.get("bootstrap", {}) or {}
    resamples = int(bootstrap_cfg.get("resamples", 1000))
    seed = int(bootstrap_cfg.get("seed", 20261227))
    risk_free = float(config.get("risk_free_rate", 0.0))
    annualization = int(config.get("annualization", 252))
    sensitivity_L = [int(x) for x in bootstrap_cfg.get("sensitivity_block_lengths", [5, 20])]
    reg = regime_map(scan["index_close"], calendar, int(config["start_date"]),
                     int(config["asof"]))
    by_variant = {}
    for rec in scan["signals"]:
        by_variant.setdefault(rec["variant_key"], []).append(rec)
    rows = []
    for vkey in variants:
        meta = VARIANT_META.get(vkey, ("XG", "legacy", vkey, "baseline"))
        filtered, _ = filter_window_signals(
            by_variant.get(vkey, []), wname, wstart, wend, calendar, holding,
            config["purge_days"], config["embargo_days"], max_defer_days=max_defer)
        if not filtered:
            continue
        for regime in ("all", "strong", "weak"):
            sub = (filtered if regime == "all"
                   else [r for r in filtered if reg.get(int(r["signal_date"])) == regime])
            if not sub:
                continue
            sim = simulate_with_boundary_purge(
                sub, scan["stock_map"], calendar, wstart, wend, cost,
                holding, capacity, portfolio_cfg, False, limit_policy_mode=limit_mode,
                delisting_recovery_rate=float(config.get("delisting_recovery_rate", 1.0)))
            nav = np.array([float(r["nav"]) for r in sim["nav"]], dtype=float)
            if len(nav) < 3:
                continue
            nav_ret = np.diff(nav) / nav[:-1]
            ppw = optimal_block_length(nav_ret)
            default_L = max(int(math.ceil(ppw["stationary"])), holding)
            default_L = min(max(1, default_L), max(1, len(nav_ret)))
            lengths = sorted(set([default_L] + [max(1, min(x, len(nav_ret))) for x in sensitivity_L]))
            for L in lengths:
                boot = stationary_bootstrap_ci(
                    nav_ret, mean_block_length=L, resamples=resamples, seed=seed,
                    risk_free=risk_free, annualization=annualization)
                rule = ("ppw_default=max(ppw_stationary,holding_days)"
                        if L == default_L else f"fixed_sensitivity_L={L}")
                rows.append(dict(
                    variant_key=vkey, strategy=meta[0], scope=meta[1],
                    window=wname, cost_scenario=cname, regime=regime,
                    nav_days=len(nav), return_obs=len(nav_ret),
                    ppw_stationary=round(ppw["stationary"], 4),
                    ppw_circular=round(ppw["circular"], 4),
                    holding_days=holding,
                    default_block_length=default_L,
                    block_length=L, block_length_rule=rule,
                    method=boot.get("method"), resamples=resamples, seed=seed,
                    mean_daily_pct_ci_low=boot["mean_daily_pct_ci"][0],
                    mean_daily_pct_ci_high=boot["mean_daily_pct_ci"][1],
                    sharpe_ci_low=boot["sharpe_ci"][0],
                    sharpe_ci_high=boot["sharpe_ci"][1],
                    cumulative_pct_ci_low=boot["cumulative_pct_ci"][0],
                    cumulative_pct_ci_high=boot["cumulative_pct_ci"][1],
                    cagr_pct_ci_low=boot.get("cagr_pct_ci", [None, None])[0],
                    cagr_pct_ci_high=boot.get("cagr_pct_ci", [None, None])[1],
                ))
    return rows


def experiment_registry(config):
    """Full attempt registry and blind-sample labels (anti-selection)."""
    cost_scenarios = sorted((config.get("cost_scenarios") or {}).keys())
    windows = sorted((config.get("windows") or {}).keys())
    variants = [dict(variant_key=k, strategy=v[0], scope=v[1], variant=v[2], kind=v[3],
                     adopted_as="pre_registered_variant_not_selected_by_performance")
                for k, v in sorted(VARIANT_META.items())]
    attempts = [
        {"id": "R1-NAV-DUP-OVERWRITE", "stage": "R1", "status": "failed_and_fixed",
         "note": "同标的重复信号覆盖持仓导致NAV为负；增加already_held拒买与NAV非负断言，废弃旧运行目录"},
        {"id": "R1-CASH-OVERDRAW", "stage": "R1", "status": "failed_and_fixed",
         "note": "固定槽位预算超过剩余现金导致现金为负；改为预算约束并保留no_cash分支"},
        {"id": "R2-CE-R2-01..10", "stage": "R2", "status": "failed_and_fixed",
         "note": "10项R2反例已在R3修复并复跑；反例脚本保留为回归测试"},
        {"id": "R3-CE-R3-01..08", "stage": "R3", "status": "fixed_in_R5",
         "note": "强弱市1日前视、开盘收盘泄露、窗口KeyError、gpcw覆盖gbbq、佣金含税费、XG4 top_ok等；R4半成品+R5补全"},
        {"id": "R4-INTERRUPTED", "stage": "R4", "status": "interrupted_not_accepted",
         "note": "R4中断候选未验收，仅71源文件+1合成输入；R5原位延续并重跑全部验收"},
        {"id": "R5-CONSERVATIVE-LIMIT-BOUND", "stage": "R5", "status": "adopted_as_sensitivity_not_selection",
         "note": "历史ST状态unknown，乐观上界/保守下界并列披露，不据此选择参数或门槛"},
        {"id": "R6-P0-P1-REMEDIATION", "stage": "R6", "status": "fixed_and_documented",
         "note": "滑点钳制/止盈漏判/配股隔离/退市日期与回收率/100股整手+5元保底/走步2016-2026/PPW+DSR/漏斗/除权事件全部修复并回归"},
        {"id": "PARAM-GRID-SEARCH", "stage": "R6", "status": "not_performed_prohibited",
         "note": "未做参数网格搜索；生产公式与门槛冻结；全部变体预先登记并全量披露"},
    ]
    return {
        "registry_version": config.get("experiment_registry_version"),
        "status": "Research Only / HOLD",
        "research_version": config.get("research_version"),
        "selection_rule": ("No best-parameter selection; every pre-registered variant, "
                           "ablation, cost scenario and window is reported, including "
                           "failed/abandoned attempts."),
        "variants": variants,
        "variant_count": len(variants),
        "cost_scenarios": cost_scenarios,
        "windows": windows,
        "capacities": config.get("capacities"),
        "bootstrap": config.get("bootstrap"),
        "attempts": attempts,
        "blind_sample_labels": {
            **{w: "viewed_non_blind" for w in windows},
            "post_20261228_future": "pre_registered_not_evaluated_blind_holdout",
            "note": ("None of the evaluated historical windows are blind out-of-sample; "
                     "R1-R6 iterations viewed them. Only post-20261228 is pre-registered future holdout."),
        },
        "walk_forward_note": ("Single non-redundant purged walk-forward fold set covers "
                              "2018-2026; rolling and expanding share identical test "
                              "windows because production parameters are frozen; "
                              "train_rows_expanding reports the true growing length."),
    }
