"""固定样本三日模拟真实性对照（只读实际库，输出本地 CSV/Markdown）。

样本一：由输入 XG3 名单目录与 ``--asof`` 动态推导信号日、次一交易日入场
日、第三日与截断序列。样本二：旧版周池历史固定 50 名单（51 周，2025-12-19
至 2026-12-11），用于补充执行边界覆盖与互不重叠的前后半段对照。两个样本
均不重新选股、不覆盖既有结果。
"""
import argparse
import csv
import json
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path

_WEEKLY_DIR = Path(__file__).resolve().parents[2]
if str(_WEEKLY_DIR) not in sys.path:
    sys.path.insert(0, str(_WEEKLY_DIR))

import numpy as np
import pandas as pd

from adjustment import causal_adjust
from market_calendar import load_trading_days
import simulate

TP_LIST = (0, 10)
TRAIN_END = 20260612
TEST_START = 20260618


def connect_ro(path):
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    return con


def load_legacy_lists(path):
    raw = pd.read_csv(path, dtype={"symbol": str})
    orig = (raw[(raw["策略"] == "原周池") & (raw["持期"] == 5)][["date", "symbol"]]
            .drop_duplicates().sort_values(["date"]))
    lists = []
    for day, group in orig.groupby("date", sort=True):
        symbols = group["symbol"].tolist()
        if len(symbols) != 50 or len(set(symbols)) != 50 or len(symbols) > 50:
            raise ValueError(f"旧版样本 {day} 名单数量或唯一性异常")
        lists.append((int(day), symbols))
    return lists


def load_legacy_meta(path):
    raw = pd.read_csv(path, dtype={"symbol": str})
    orig = (raw[(raw["策略"] == "原周池") & (raw["持期"] == 5)][["date", "symbol"]]
            .drop_duplicates())
    return orig


def collect_quotes(db, lists, asof):
    return {sig: {sym: simulate.load_quotes(db, sym, sig, asof) for sym in syms}
            for sig, syms in lists}


def signal_close_adjusted(db, symbol, signal, asof):
    """Signal-day close converted through the same causal_adjust as quotes.

    The signal day is the first bar of the adjustment window (scale 1.0), so
    this returns the signal close in the exact same causal-adjusted basis as
    ``simulate.load_quotes`` entry bars.  An ex-rights event on the entry day
    therefore cannot create a spurious split-sized overnight gap.
    """
    rows = db.execute(
        """SELECT date,open_raw,high_raw,low_raw,close_raw,volume_shares
           FROM daily_prices WHERE symbol=? AND date BETWEEN ? AND ? AND volume_shares>0
           ORDER BY date""", (symbol, signal, asof)).fetchall()
    if not rows or rows[0][0] != signal:
        raise ValueError(f"{symbol} 缺少信号日 {signal} 收盘价")
    try:
        events = db.execute(
            """SELECT date,m_factor,c_amount FROM adjust_events
               WHERE symbol=? AND date>? AND date<=? ORDER BY date,seq""",
            (symbol, signal, asof)).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            raise ValueError("缺少 adjust_events 表，无法计算因果复权信号日收盘") from exc
        raise
    adj = causal_adjust(
        [r[0] for r in rows],
        [r[1] for r in rows], [r[2] for r in rows],
        [r[3] for r in rows], [r[4] for r in rows],
        [tuple(e) for e in events],
    )
    return float(adj["close_adj"][0])


def calendar_upto(db, asof):
    return load_trading_days(db, end=asof, context="backtest_truthfulness.calendar_upto")


def run_cached(quotes, calendar, lists, asof, *, cost=0.1, slippage=0.0, legacy_limits=False):
    pos = {d: i for i, d in enumerate(calendar)}
    free_after = {0: 0, 10: 0}
    out = []
    for signal, syms in sorted(lists, key=lambda item: item[0]):
        if signal > asof:
            continue
        days = calendar[pos[signal] + 1:]
        for tp in free_after:
            live = bool(days and days[0] > free_after[tp])
            batch = {s: simulate.outcome(quotes[signal][s], days, tp, cost=cost,
                                         slippage=slippage, legacy_limits=legacy_limits)
                     for s in syms}
            pending = any(v[0].startswith("待") for v in batch.values())
            pnl = sum(v[2] or 0 for v in batch.values()) / len(syms)
            if live:
                exits = [v[1] for v in batch.values() if v[1]]
                free_after[tp] = asof if pending else max(exits, default=0)
            for sym, (state, exit_day, net) in batch.items():
                out.append(dict(signal=signal, symbol=sym, take_profit=tp, included=int(live),
                                entry=days[0] if days and state != "未买入" else "",
                                status=state, exit=exit_day, net_pct=net,
                                batch_net_pct=None if pending else pnl))
    return out


def split_of(signal):
    if signal <= TRAIN_END:
        return "train"
    if signal >= TEST_START:
        return "test"
    raise ValueError(f"信号日 {signal} 不在预设前后半段内")


def annotate_reasons(df, quotes, calendar, asof):
    pos = {d: i for i, d in enumerate(calendar)}

    def one(row):
        signal = int(row.signal)
        days = calendar[pos[signal] + 1:]
        q = quotes[signal][row.symbol]
        if row.status == "未买入":
            return "停牌/无行情" if (not days or days[0] not in q) else "开盘涨停/阈值"
        if row.status == "顺延":
            return "到期停牌" if (len(days) < 3 or days[2] not in q) else "收盘跌停封板"
        return row.status
    return df.assign(reason=[one(r) for r in df.itertuples()])


def _exit_value(value):
    if value is None:
        return None
    text = str(value).strip()
    if text in ("", "nan", "None"):
        return None
    return int(value)


def batch_table(df):
    rows = []
    for (signal, tp), g in df.groupby(["signal", "take_profit"], sort=True):
        filled = int(g.net_pct.notna().sum())
        pending = bool(g.status.str.startswith("待").any())
        net_full = float(g.batch_net_pct.dropna().iloc[0]) if g.batch_net_pct.notna().any() else None
        net_tradable = float(g.net_pct.mean()) if filled else None
        exits = [_exit_value(x) for x in g.exit]
        exits = [x for x in exits if x is not None]
        rows.append(dict(
            signal=int(signal), take_profit=int(tp), included=int(g.included.iloc[0]),
            pending=pending, n_symbols=int(len(g)), filled=filled, unfilled=int(len(g) - filled),
            batch_net_cash=None if pending else net_full,
            batch_net_tradable=None if pending else net_tradable,
            exit_max=max(exits) if exits else None))
    return rows


def net_stats(nets):
    vals = np.asarray([x for x in nets if x is not None], dtype=float)
    if len(vals) == 0:
        return {}
    nav = np.cumprod(1 + vals / 100)
    dd = float((nav / np.maximum.accumulate(nav) - 1).min() * 100)
    return dict(n=len(vals), mean=float(vals.mean()), median=float(np.median(vals)),
                std=float(vals.std(ddof=1)) if len(vals) > 1 else float("nan"),
                win=float((vals > 0).mean()), p05=float(np.quantile(vals, 0.05)),
                worst=float(vals.min()), best=float(vals.max()),
                cum=float((nav[-1] - 1) * 100), maxdd=dd)


def nav_series(df, quotes, calendar, start, end, tp):
    """每日盯市净值，仅遍历交易日历；退出日不在交易日历时以最后有效净值平仓。"""
    window = [d for d in calendar if start <= d <= end]
    sub = df[(df.take_profit == tp) & (df.included == 1)]
    batches = []
    for signal, g in sub.groupby("signal", sort=True):
        pos = calendar.index(int(signal))
        days = calendar[pos + 1:]
        if not days:
            continue
        pending = g["status"].astype(str).str.startswith("待").any()
        exits = [_exit_value(x) for x in g.exit]
        exits = [x for x in exits if x is not None]
        exit_max = end if pending or not exits else max(exits)
        batches.append((int(signal), g, days, days[0], exit_max))
    nav = {}
    base = 1.0
    last_nav = 1.0
    bi = 0
    cur = None
    last_value = {}
    for d in window:
        if cur is None and bi < len(batches) and batches[bi][3] <= d:
            cur = batches[bi]
            last_value = {}
        if cur is not None:
            signal, g, days, entry_day, exit_max = cur
            if d > exit_max:
                # 退出日不是交易日（周末、节假日或异常日期）：沿用最后有效交易日净值并释放批次。
                base = last_nav
                cur = None
                bi += 1
                if bi < len(batches) and batches[bi][3] <= d:
                    cur = batches[bi]
                    last_value = {}
        if cur is not None:
            signal, g, days, entry_day, exit_max = cur
            if entry_day <= d <= exit_max:
                vals = []
                for r in g.itertuples():
                    if r.status == "未买入" or not r.entry:
                        vals.append(1.0)
                        continue
                    exit_value = _exit_value(r.exit)
                    if exit_value is not None and d >= exit_value:
                        vals.append(1.0 + (r.net_pct or 0) / 100)
                        continue
                    q = quotes[signal][r.symbol]
                    v = q[d][2] / q[entry_day][0] if d in q else last_value.get(r.symbol, 1.0)
                    last_value[r.symbol] = v
                    vals.append(v)
                nav[d] = base * sum(vals) / len(vals)
                last_nav = nav[d]
                if d == exit_max:
                    base = last_nav
                    cur = None
                    bi += 1
                continue
        nav[d] = base
        last_nav = base
    return pd.Series(nav, dtype=float)


def describe_counts(values):
    return ";".join(f"{k}:{v}" for k, v in sorted(values.items()))


def truncate_db(full, symbols, asof, path):
    """Create a raw-price-only prefix database to verify causal adjustment.

    Only raw OHLC and ``adjust_events`` up to ``asof`` are copied.  No stored
    ``*_qfq`` column is included, so a match proves the replay uses raw prices
    plus corporate actions and is invariant to later dividends/splits.
    """
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE trading_calendar(date INTEGER PRIMARY KEY, is_trading INTEGER)")
    con.executemany("INSERT INTO trading_calendar VALUES(?,1)",
                    full.execute("SELECT date FROM trading_calendar WHERE is_trading=1 AND date<=? ORDER BY date", (asof,)).fetchall())
    con.execute("""CREATE TABLE daily_prices(symbol TEXT, date INTEGER,
        open_raw INTEGER, high_raw INTEGER, low_raw INTEGER, close_raw INTEGER,
        volume_shares INTEGER)""")
    con.execute("""CREATE TABLE adjust_events(symbol TEXT, date INTEGER, source TEXT,
        seq INTEGER, m_factor REAL, c_amount REAL)""")
    for sym in symbols:
        rows = full.execute("""SELECT date,open_raw,high_raw,low_raw,close_raw,volume_shares
            FROM daily_prices WHERE symbol=? AND date<=? ORDER BY date""", (sym, asof)).fetchall()
        con.executemany("INSERT INTO daily_prices VALUES(?,?,?,?,?,?,?)",
                        [(sym,) + tuple(r) for r in rows])
        events = full.execute("""SELECT symbol,date,source,seq,m_factor,c_amount
            FROM adjust_events WHERE symbol=? AND date<=? ORDER BY date,seq""", (sym, asof)).fetchall()
        con.executemany("INSERT INTO adjust_events VALUES(?,?,?,?,?,?)", events)
    con.commit()
    return con


def execution_alignment_rows(xg3_df, xg3_symbols, quotes, xg3_signal, xg3_days, sig_closes):
    """Signal-date vs executable-return alignment, safe to suspended bars.

    Missing entry bars skip the symbol for entry-based metrics; missing day-2
    or day-3 bars skip only the affected metrics and are counted explicitly.
    Notes never include raw stock codes.
    """
    entry_day, day2, exit_day = xg3_days[0], xg3_days[1], xg3_days[2]
    gaps, rets, sig_holds, entry_close_rets, highs, lows = [], [], [], [], [], []
    missing_entry = missing_day2 = missing_exit = 0
    for sym in xg3_symbols:
        bars = quotes[sym]
        # R3-FIX-9: sig_closes must already be in the same causal-adjusted
        # basis as bars[entry_day][0] (see signal_close_adjusted()).
        sig_close = sig_closes[sym]
        if entry_day not in bars:
            missing_entry += 1
            continue
        entry_open = bars[entry_day][0]
        gaps.append(entry_open / sig_close - 1)
        if exit_day in bars:
            exit_close = bars[exit_day][2]
            rets.append(exit_close / entry_open - 1)
            sig_holds.append(exit_close / sig_close - 1)
            entry_close_rets.append(exit_close / bars[entry_day][2] - 1)
        else:
            missing_exit += 1
        observed = [bars[d] for d in (day2, exit_day) if d in bars]
        if day2 not in bars:
            missing_day2 += 1
        if observed:
            highs.append(max(b[1] for b in observed) / entry_open - 1)
            lows.append(min(b[7] for b in observed) / entry_open - 1)

    def pct(x):
        return round(float(np.asarray(x).mean() * 100), 4) if len(x) else None

    def median_pct(x):
        return round(float(np.median(x) * 100), 4) if len(x) else None

    def fmt_pct(value):
        return "" if value is None else f"{value:.4f}"

    tp_count = int(((xg3_df.take_profit == 10) & (xg3_df.status == "止盈")).sum())
    base_rows = xg3_df[xg3_df.take_profit == 0]
    unfilled_count = int((base_rows.status == "未买入").sum())
    suspended_count = int((base_rows.reason == "停牌/无行情").sum())
    exec_rows = [
        ("signal_date", str(xg3_signal), "信号日收盘形成名单"),
        ("entry_date", str(entry_day), "次一交易日开盘买入"),
        ("exit_date", str(exit_day), "第 3 日收盘退出"),
        ("observed_symbols", str(len(gaps)), f"可观测入场样本；入场日停牌/缺失 {missing_entry} 只"),
        ("missing_exit_day2", str(missing_day2), "第 2 日停牌/缺失笔数（安全跳过）"),
        ("missing_exit_day3", str(missing_exit), "第 3 日停牌/缺失笔数（安全跳过）"),
        ("overnight_gap_mean_pct", fmt_pct(pct(gaps)), "入场开盘相对信号日收盘(同口径因果复权)"),
        ("overnight_gap_median_pct", fmt_pct(median_pct(gaps)), ""),
        ("overnight_gap_positive", str(int((np.asarray(gaps) > 0).sum())) if gaps else "0",
         f"共 {len(gaps)} 只可观测"),
        ("overnight_gap_min_pct", fmt_pct(round(float(np.min(gaps) * 100), 4) if gaps else None), ""),
        ("overnight_gap_max_pct", fmt_pct(round(float(np.max(gaps) * 100), 4) if gaps else None), ""),
        ("entry_to_exit_gross_mean_pct", fmt_pct(pct(rets)), "开盘买入至第 3 日收盘"),
        ("entry_to_exit_net_mean_pct", fmt_pct(None if pct(rets) is None else round(pct(rets) - 0.1, 4)),
         "扣 0.10 个百分点"),
        ("signal_close_to_exit_gross_mean_pct", fmt_pct(pct(sig_holds)), "假设信号日收盘买入的对照"),
        ("signal_close_to_exit_net_mean_pct",
         fmt_pct(None if pct(sig_holds) is None else round(pct(sig_holds) - 0.1, 4)),
         "扣 0.10 个百分点"),
        ("entry_close_to_exit_gross_mean_pct", fmt_pct(pct(entry_close_rets)), "入场日收盘至退出日收盘"),
        ("max_high_excursion_mean_pct", fmt_pct(pct(highs)), "第 2、3 日可观测最高价相对入场开盘"),
        ("max_high_excursion_max_pct",
         fmt_pct(round(float(np.max(highs) * 100), 4) if highs else None),
         "最高单只（已脱敏，不输出代码）"),
        ("max_low_excursion_mean_pct", fmt_pct(pct(lows)), "第 2、3 日可观测最低价相对入场开盘（前复权）"),
        ("max_low_excursion_min_pct",
         fmt_pct(round(float(np.min(lows) * 100), 4) if lows else None), ""),
        ("take_profit_triggers", str(tp_count), "止盈组第 2、3 日触及 +10% 笔数"),
        ("unfilled", str(unfilled_count), "基准组未买入笔数（停牌或开盘涨停）"),
        ("suspended", str(suspended_count), "基准组入场日停牌/无行情笔数"),
    ]
    return exec_rows, dict(observed=len(gaps), missing_entry=missing_entry,
                           missing_day2=missing_day2, missing_exit=missing_exit)


def split_nav_end(sub, end, asof):
    """Evaluation end for a split, extending to asof while any position is pending."""
    if end is not None:
        return end
    fixed = sub[sub.included == 1]
    pending_any = bool(len(fixed) and fixed["status"].astype(str).str.startswith("待").any())
    exits = [x for x in (_exit_value(v) for v in fixed.exit) if x is not None]
    return asof if pending_any else (max(exits) if exits else asof)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--xg3-root", type=Path, required=True)
    parser.add_argument("--legacy-archive", type=Path, required=True)
    parser.add_argument("--asof", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    db = connect_ro(args.db)
    asof = args.asof
    calendar = calendar_upto(db, asof)

    xg3_lists = simulate.lists_from_root(args.xg3_root, asof)
    legacy_lists = load_legacy_lists(args.legacy_archive)
    if len(xg3_lists) != 1:
        raise ValueError("XG3 样本应为单期名单")
    xg3_signal, xg3_symbols = xg3_lists[0]
    if not 0 < len(xg3_symbols) <= 50 or len(set(xg3_symbols)) != len(xg3_symbols):
        raise ValueError("XG3 样品名单数量或唯一性异常")
    if xg3_signal not in calendar:
        raise ValueError(f"XG3 信号日 {xg3_signal} 不是交易日")
    if not calendar or calendar[-1] != asof:
        raise ValueError(f"截止日 {asof} 不是交易日")
    if len(legacy_lists) != 51:
        raise ValueError("旧版固定样本应为 51 周")
    xg3_label = f"xg3_{xg3_signal}"
    legacy_label = "legacy_51w"
    legacy_start = min(signal for signal, _ in legacy_lists)
    legacy_meta = load_legacy_meta(args.legacy_archive)

    xg3_quotes = collect_quotes(db, xg3_lists, asof)
    legacy_quotes = collect_quotes(db, legacy_lists, asof)

    # 基线结果与 simulate.simulate_lists 逐行对账
    base_cfg = dict(cost=0.1, slippage=0.0, legacy_limits=False)
    for lists, quotes, name in ((xg3_lists, xg3_quotes, "xg3"), (legacy_lists, legacy_quotes, "legacy")):
        cached = run_cached(quotes, calendar, lists, asof, **base_cfg)
        direct = list(simulate.simulate_lists(db, lists, asof, **base_cfg))
        if cached != direct:
            raise AssertionError(f"{name} 缓存复算与 simulate 不一致")

    xg3_df = pd.DataFrame(run_cached(xg3_quotes, calendar, xg3_lists, asof, **base_cfg))
    xg3_df["sample"] = xg3_label
    xg3_df["split"] = "holdout"
    legacy_df = pd.DataFrame(run_cached(legacy_quotes, calendar, legacy_lists, asof, **base_cfg))
    legacy_df["sample"] = legacy_label
    legacy_df["split"] = [split_of(int(x)) for x in legacy_df.signal]
    xg3_df = annotate_reasons(xg3_df, xg3_quotes, calendar, asof)
    legacy_df = annotate_reasons(legacy_df, legacy_quotes, calendar, asof)
    cols = ["sample", "split", "signal", "symbol", "take_profit", "included", "entry",
            "exit", "status", "reason", "net_pct", "batch_net_pct"]
    xg3_df[cols].to_csv(args.out / "trades_xg3.csv", index=False)
    legacy_df[cols].to_csv(args.out / "trades_legacy.csv", index=False)

    # 批次表与状态分布（基线）
    batch_frames = []
    for label, df in ((xg3_label, xg3_df), (legacy_label, legacy_df)):
        for split, g in (df.groupby("split") if label == legacy_label else [("holdout", df)]):
            bt = batch_table(g)
            for row in bt:
                row["sample"] = label
                row["split"] = split
                sig_rows = g[(g.signal == row["signal"]) & (g.take_profit == row["take_profit"])]
                row["unfilled_suspension"] = int((sig_rows.reason == "停牌/无行情").sum())
                row["unfilled_limit"] = int((sig_rows.reason == "开盘涨停/阈值").sum())
                row["tp_count"] = int((sig_rows.status == "止盈").sum())
                row["expiry_count"] = int((sig_rows.status == "到期").sum())
                row["defer_suspension"] = int((sig_rows.reason == "到期停牌").sum())
                row["defer_limit"] = int((sig_rows.reason == "收盘跌停封板").sum())
            batch_frames.extend(bt)
    per_batch = pd.DataFrame(batch_frames)
    per_batch.to_csv(args.out / "per_batch.csv", index=False)

    dist_rows = []
    for label, df in ((xg3_label, xg3_df), (legacy_label, legacy_df)):
        for (split, tp, status, reason), g in df.groupby(["split", "take_profit", "status", "reason"]):
            dist_rows.append(dict(sample=label, split=split, take_profit=int(tp), status=status,
                                  reason=reason, count=len(g)))
    pd.DataFrame(dist_rows).to_csv(args.out / "status_distribution.csv", index=False)

    # 敏感性与前后半段对照
    configs = [("cost", f"cost_{c:g}", dict(cost=c)) for c in (0.0, 0.05, 0.1, 0.2, 0.3, 0.6)]
    configs += [("slippage", f"slippage_{b}bp", dict(slippage=b / 10000)) for b in (0, 5, 10, 20, 30)]
    configs += [("limit_rule", "exact_limit", {}),
                ("limit_rule", "legacy_9.5_limit", dict(legacy_limits=True))]
    sens_rows = []
    for kind, name, extra in configs:
        kwargs = {**base_cfg, **extra}
        runs = {
            xg3_label: ("holdout", pd.DataFrame(run_cached(xg3_quotes, calendar, xg3_lists, asof, **kwargs))),
            "legacy_51w_all": ("all", pd.DataFrame(run_cached(legacy_quotes, calendar, legacy_lists, asof, **kwargs))),
        }
        legacy_full = runs["legacy_51w_all"][1].assign(
            split=[split_of(int(x)) for x in runs["legacy_51w_all"][1].signal])
        for sample, split, df in (
            (xg3_label, "holdout", runs[xg3_label][1]),
            (legacy_label, "train", legacy_full[legacy_full.split == "train"]),
            (legacy_label, "test", legacy_full[legacy_full.split == "test"]),
            (legacy_label, "all", legacy_full),
        ):
            for tp in TP_LIST:
                g = df[df.take_profit == tp]
                bt = batch_table(g)
                inc = [x["batch_net_cash"] for x in bt if x["included"] and x["batch_net_cash"] is not None]
                allb = [x["batch_net_cash"] for x in bt if x["batch_net_cash"] is not None]
                trad = [x["batch_net_tradable"] for x in bt if x["included"] and x["batch_net_tradable"] is not None]
                st = net_stats(inc)
                fixed = g[g.included == 1]
                filled = int(fixed.net_pct.notna().sum())
                sens_rows.append(dict(
                    sample=sample, split=split, config_kind=kind, config=name,
                    take_profit=tp, weeks=len(bt), included_batches=sum(x["included"] for x in bt),
                    excluded_batches=sum(1 - x["included"] for x in bt),
                    filled_trades=filled, unfilled_trades=int(len(fixed) - filled),
                    mean_included_pct=st.get("mean"), median_included_pct=st.get("median"),
                    std_included_pct=st.get("std"), win_rate=st.get("win"),
                    p05_pct=st.get("p05"), worst_pct=st.get("worst"), best_pct=st.get("best"),
                    cum_included_pct=st.get("cum"), maxdd_batch_pct=st.get("maxdd"),
                    mean_all_batches_pct=float(np.mean(allb)) if allb else None,
                    mean_tradable_subset_pct=float(np.mean(trad)) if trad else None,
                    avg_filled_names=float(filled / max(1, sum(x["included"] for x in bt)))))
    sens = pd.DataFrame(sens_rows)
    sens.to_csv(args.out / "sensitivity.csv", index=False)

    # 每日盯市净值与风险指标（基线）
    nav_rows = []
    nav_map = {}
    for label, df, quotes, splits in (
        (xg3_label, xg3_df, xg3_quotes, [("holdout", xg3_signal, asof)]),
        (legacy_label, legacy_df, legacy_quotes, [("train", legacy_start, None),
                                                   ("test", TEST_START, asof),
                                                   ("all", legacy_start, asof)]),
    ):
        for split, start, end in splits:
            sub = df if split == "all" else df[df.split == split]
            if not len(sub):
                continue
            split_end = split_nav_end(sub, end, asof)
            for tp in TP_LIST:
                s = nav_series(sub, quotes, calendar, start, split_end, tp)
                nav_map[(label, split, tp)] = s
                for date, value in s.items():
                    nav_rows.append(dict(sample=label, split=split, take_profit=tp,
                                         date=int(date), nav=round(float(value), 6)))
    pd.DataFrame(nav_rows).to_csv(args.out / "daily_nav.csv", index=False)

    risk_rows = []
    for label, df in ((xg3_label, xg3_df), (legacy_label, legacy_df)):
        splits = ["holdout"] if label == xg3_label else ["train", "test", "all"]
        for split in splits:
            sub = df if split == "all" else df[df.split == split]
            for tp in TP_LIST:
                g = sub[sub.take_profit == tp]
                bt = batch_table(g)
                inc = [x["batch_net_cash"] for x in bt if x["included"] and x["batch_net_cash"] is not None]
                st = net_stats(inc)
                nav = nav_map.get((label, split, tp))
                if nav is not None and len(nav) > 1:
                    nav_dd = float((nav / nav.cummax() - 1).min() * 100)
                    vol = float(nav.pct_change().dropna().std() * 100)
                else:
                    nav_dd = vol = None
                fixed = g[g.included == 1]
                risk_rows.append(dict(
                    sample=label, split=split, take_profit=tp,
                    weeks=len(bt), included_batches=sum(x["included"] for x in bt),
                    excluded_batches=sum(1 - x["included"] for x in bt),
                    filled_trades=int(fixed.net_pct.notna().sum()),
                    unfilled_trades=int(fixed.net_pct.isna().sum()),
                    mean_batch_net_pct=st.get("mean"), median_batch_net_pct=st.get("median"),
                    std_batch_net_pct=st.get("std"), win_rate=st.get("win"),
                    p05_batch_net_pct=st.get("p05"), worst_batch_net_pct=st.get("worst"),
                    best_batch_net_pct=st.get("best"), cum_batch_net_pct=st.get("cum"),
                    maxdd_batch_pct=st.get("maxdd"), daily_maxdd_pct=nav_dd,
                    daily_vol_pct=vol))
    risk = pd.DataFrame(risk_rows)
    risk.to_csv(args.out / "risk_metrics.csv", index=False)

    # 截断不变性与待处理状态（XG3 固定样本，动态截断序列）
    xg3_pos = calendar.index(xg3_signal)
    xg3_days = calendar[xg3_pos + 1:]
    cut_days = [xg3_signal] + xg3_days
    trunc_rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for cut in cut_days:
            full_rows = list(simulate.simulate_lists(db, xg3_lists, cut, **base_cfg))
            tcon = truncate_db(db, xg3_symbols, cut, str(Path(tmp) / f"t{cut}.db"))
            try:
                trunc_rows_raw = list(simulate.simulate_lists(tcon, xg3_lists, cut, **base_cfg))
            finally:
                tcon.close()
            match = full_rows == trunc_rows_raw
            df = pd.DataFrame(full_rows)
            for tp in TP_LIST:
                g = df[df.take_profit == tp]
                pending = bool(g.status.str.startswith("待").any())
                mtm = None
                days = xg3_days
                if pending and days and cut >= days[0]:
                    entry = days[0]
                    ratios = []
                    for sym in xg3_symbols:
                        q = xg3_quotes[xg3_signal][sym]
                        if entry in q and cut in q:
                            ratios.append(q[cut][2] / q[entry][0] - 1)
                    mtm = float(np.mean(ratios) * 100) if ratios else None
                trunc_rows.append(dict(
                    asof=cut, take_profit=tp, rows=len(g), included=int(g.included.iloc[0]),
                    pending=pending, status_counts=describe_counts(Counter(g.status)),
                    batch_net_pct=(None if pending else float(g.batch_net_pct.dropna().iloc[0])),
                    pending_mtm_pct=mtm, truncation_match=match))
    pd.DataFrame(trunc_rows).to_csv(args.out / "asof_truncation.csv", index=False)

    # XG3 信号日与成交假设分离（日期全部由输入名单与交易日历动态推导）
    if len(xg3_days) < 3:
        raise ValueError("XG3 样本不足三个交易日，无法计算执行边界")
    q = xg3_quotes[xg3_signal]
    sig_closes = {s: signal_close_adjusted(db, s, xg3_signal, asof) for s in xg3_symbols}
    exec_rows, _alignment_counts = execution_alignment_rows(
        xg3_df, xg3_symbols, q, xg3_signal, xg3_days, sig_closes)
    pd.DataFrame(exec_rows, columns=["metric", "value", "note"]).to_csv(
        args.out / "xg3_signal_vs_execution.csv", index=False)

    # 自动汇总 Markdown，便于逐项对照；正式结论另写报告
    lines = ["# T2 自动汇总表", "",
             "基线设定：次日开盘等权买入，买入日计第 1 日，第 3 日收盘退出，止盈对照组从第 2 日"
             "起触及 +10% 止盈，成本 0.10 个百分点，单边滑点 0，精确涨跌停价与除权参考价。",
             "未成交（停牌或开盘涨停）按现金 0 计入全池等权；可成交子集只对实际成交个股等权。", "",
             "## 基线风险与回报", ""]
    lines.append("| 样本 | 分段 | 止盈 | 周数 | 纳入批次 | 成交 | 未成交 | 批次均值% | 中位% | 胜率 | 5%分位% | 最差% | 累计% | 批次最大回撤% | 日度最大回撤% |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for r in risk_rows:
        fmt = lambda v: "" if v is None or (isinstance(v, float) and np.isnan(v)) else (
            f"{v:.3f}" if isinstance(v, float) else str(v))
        lines.append(f"| {r['sample']} | {r['split']} | {r['take_profit']} | {r['weeks']} | "
                     f"{r['included_batches']} | {r['filled_trades']} | {r['unfilled_trades']} | "
                     f"{fmt(r['mean_batch_net_pct'])} | {fmt(r['median_batch_net_pct'])} | "
                     f"{fmt(r['win_rate'])} | {fmt(r['p05_batch_net_pct'])} | "
                     f"{fmt(r['worst_batch_net_pct'])} | {fmt(r['cum_batch_net_pct'])} | "
                     f"{fmt(r['maxdd_batch_pct'])} | {fmt(r['daily_maxdd_pct'])} |")
    lines += ["", "## 旧版固定样本状态与原因分布（基线）", "",
              "| 分段 | 止盈 | 状态 | 原因 | 笔数 |", "|---|---:|---|---|---:|"]
    for row in dist_rows:
        if row["sample"] == legacy_label:
            lines.append(f"| {row['split']} | {row['take_profit']} | {row['status']} | {row['reason']} | {row['count']} |")
    lines += ["", "## 成本、滑点与阈值敏感性（纳入批次均值 %）", "",
              "| 样本 | 分段 | 配置 | 止盈 | 纳入批次 | 均值% | 累计% | 全部批次均值% | 可成交子集均值% | 未成交 |",
              "|---|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for _, r in sens[sens["config"].isin(["cost_0", "cost_0.1", "cost_0.3", "cost_0.6",
                                          "slippage_10bp", "slippage_30bp",
                                          "exact_limit", "legacy_9.5_limit"])].iterrows():
        fmt = lambda v: "" if pd.isna(v) else f"{v:.3f}"
        lines.append(f"| {r['sample']} | {r['split']} | {r['config']} | {int(r['take_profit'])} | "
                     f"{int(r['included_batches'])} | {fmt(r['mean_included_pct'])} | "
                     f"{fmt(r['cum_included_pct'])} | {fmt(r['mean_all_batches_pct'])} | "
                     f"{fmt(r['mean_tradable_subset_pct'])} | {int(r['unfilled_trades'])} |")
    lines += ["", "## XG3 固定样本 asof 截断与待处理", "",
              "| asof | 止盈 | 状态计数 | 纳入 | 待处理 | 批次净收益% | 待处理盯市% | 截断一致 |",
              "|---:|---:|---|---:|---|---:|---:|---|"]
    for r in trunc_rows:
        lines.append(f"| {r['asof']} | {r['take_profit']} | {r['status_counts']} | {r['included']} | "
                     f"{r['pending']} | {'' if r['batch_net_pct'] is None else round(r['batch_net_pct'], 4)} | "
                     f"{'' if r['pending_mtm_pct'] is None else round(r['pending_mtm_pct'], 4)} | {r['truncation_match']} |")
    lines += ["", "## XG3 信号日与成交假设分离", "",
              "| 指标 | 数值 | 说明 |", "|---|---:|---|"]
    for m, v, n in exec_rows:
        lines.append(f"| {m} | {v} | {n} |")
    (args.out / "summary_tables.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    db.close()
    print("outputs written to", args.out)


if __name__ == "__main__":
    main()
