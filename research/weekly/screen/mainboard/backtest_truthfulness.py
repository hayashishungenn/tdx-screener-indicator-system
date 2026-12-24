"""固定样本三日模拟真实性对照（只读实际库，输出本地 CSV/Markdown）。

样本一：XG3 主板 20261218 名单，信号日 20261218，持有期 20261221 至 20261224。
样本二：旧版周池历史固定 50 名单（51 周，2025-12-19 至 2026-12-11），用于补充
执行边界覆盖与互不重叠的前后半段对照。两个样本均不重新选股、不覆盖既有结果。
"""
import argparse
import csv
import json
import sqlite3
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

import simulate

TP_LIST = (0, 10)
TRAIN_END = 20260612
TEST_START = 20260618


def connect_ro(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)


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


def calendar_upto(db, asof):
    return [d for d, in db.execute(
        "SELECT date FROM trading_calendar WHERE is_trading=1 AND date<=? ORDER BY date", (asof,))]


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


def batch_table(df):
    rows = []
    for (signal, tp), g in df.groupby(["signal", "take_profit"], sort=True):
        filled = int(g.net_pct.notna().sum())
        pending = bool(g.status.str.startswith("待").any())
        net_full = float(g.batch_net_pct.dropna().iloc[0]) if g.batch_net_pct.notna().any() else None
        net_tradable = float(g.net_pct.mean()) if filled else None
        exits = [int(x) for x in g.exit if x]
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
        exits = [int(x) for x in g.exit if x]
        exit_max = max(exits) if exits else end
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
                    if r.exit and d >= int(r.exit):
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
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE trading_calendar(date INTEGER PRIMARY KEY, is_trading INTEGER)")
    con.executemany("INSERT INTO trading_calendar VALUES(?,1)",
                    full.execute("SELECT date FROM trading_calendar WHERE is_trading=1 AND date<=? ORDER BY date", (asof,)).fetchall())
    con.execute("""CREATE TABLE daily_prices(symbol TEXT, date INTEGER, open_qfq INTEGER,
        high_qfq INTEGER, close_qfq INTEGER, open_raw INTEGER, close_raw INTEGER,
        low_raw INTEGER, volume_shares INTEGER, low_qfq INTEGER)""")
    con.execute("""CREATE TABLE adjust_events(symbol TEXT, date INTEGER, source TEXT,
        seq INTEGER, m_factor REAL, c_amount REAL)""")
    for sym in symbols:
        rows = full.execute("""SELECT date,open_qfq,high_qfq,close_qfq,open_raw,close_raw,low_raw,volume_shares,low_qfq
            FROM daily_prices WHERE symbol=? AND date<=? ORDER BY date""", (sym, asof)).fetchall()
        con.executemany("INSERT INTO daily_prices VALUES(?,?,?,?,?,?,?,?,?,?)",
                        [(sym,) + tuple(r) for r in rows])
        events = full.execute("""SELECT symbol,date,source,seq,m_factor,c_amount
            FROM adjust_events WHERE symbol=? AND date<=? ORDER BY date,seq""", (sym, asof)).fetchall()
        con.executemany("INSERT INTO adjust_events VALUES(?,?,?,?,?,?)", events)
    con.commit()
    return con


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
    if len(xg3_lists) != 1 or xg3_lists[0][0] != 20261218 or len(xg3_lists[0][1]) != 50:
        raise ValueError("XG3 固定样本应为 20261218 的 50 只名单")
    if len(legacy_lists) != 51:
        raise ValueError("旧版固定样本应为 51 周")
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
    xg3_df["sample"] = "xg3_20261218"
    xg3_df["split"] = "holdout"
    legacy_df = pd.DataFrame(run_cached(legacy_quotes, calendar, legacy_lists, asof, **base_cfg))
    legacy_df["sample"] = "legacy_51w"
    legacy_df["split"] = [split_of(int(x)) for x in legacy_df.signal]
    xg3_df = annotate_reasons(xg3_df, xg3_quotes, calendar, asof)
    legacy_df = annotate_reasons(legacy_df, legacy_quotes, calendar, asof)
    cols = ["sample", "split", "signal", "symbol", "take_profit", "included", "entry",
            "exit", "status", "reason", "net_pct", "batch_net_pct"]
    xg3_df[cols].to_csv(args.out / "trades_xg3.csv", index=False)
    legacy_df[cols].to_csv(args.out / "trades_legacy.csv", index=False)

    # 批次表与状态分布（基线）
    batch_frames = []
    for label, df in (("xg3_20261218", xg3_df), ("legacy_51w", legacy_df)):
        for split, g in (df.groupby("split") if label == "legacy_51w" else [("holdout", df)]):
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
    for label, df in (("xg3_20261218", xg3_df), ("legacy_51w", legacy_df)):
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
            "xg3_20261218": ("holdout", pd.DataFrame(run_cached(xg3_quotes, calendar, xg3_lists, asof, **kwargs))),
            "legacy_51w_all": ("all", pd.DataFrame(run_cached(legacy_quotes, calendar, legacy_lists, asof, **kwargs))),
        }
        legacy_full = runs["legacy_51w_all"][1].assign(
            split=[split_of(int(x)) for x in runs["legacy_51w_all"][1].signal])
        for sample, split, df in (
            ("xg3_20261218", "holdout", runs["xg3_20261218"][1]),
            ("legacy_51w", "train", legacy_full[legacy_full.split == "train"]),
            ("legacy_51w", "test", legacy_full[legacy_full.split == "test"]),
            ("legacy_51w", "all", legacy_full),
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
        ("xg3_20261218", xg3_df, xg3_quotes, [("holdout", 20261218, asof)]),
        ("legacy_51w", legacy_df, legacy_quotes, [("train", 20251219, None),
                                                   ("test", TEST_START, asof),
                                                   ("all", 20251219, asof)]),
    ):
        for split, start, end in splits:
            sub = df if split == "all" else df[df.split == split]
            if not len(sub):
                continue
            split_end = end
            if split_end is None:
                exits = [int(x) for x in sub[sub.included == 1].exit if x]
                split_end = max(exits) if exits else asof
            for tp in TP_LIST:
                s = nav_series(sub, quotes, calendar, start, split_end, tp)
                nav_map[(label, split, tp)] = s
                for date, value in s.items():
                    nav_rows.append(dict(sample=label, split=split, take_profit=tp,
                                         date=int(date), nav=round(float(value), 6)))
    pd.DataFrame(nav_rows).to_csv(args.out / "daily_nav.csv", index=False)

    risk_rows = []
    for label, df in (("xg3_20261218", xg3_df), ("legacy_51w", legacy_df)):
        splits = ["holdout"] if label == "xg3_20261218" else ["train", "test", "all"]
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

    # 截断不变性与待处理状态（XG3 固定样本）
    symbols = xg3_lists[0][1]
    trunc_rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for cut in (20261218, 20261221, 20261222, 20261223, 20261224):
            full_rows = list(simulate.simulate_lists(db, xg3_lists, cut, **base_cfg))
            tcon = truncate_db(db, symbols, cut, str(Path(tmp) / f"t{cut}.db"))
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
                days = [d for d in calendar if d > 20261218]
                if pending and cut >= days[0]:
                    entry = days[0]
                    ratios = []
                    for sym in symbols:
                        q = xg3_quotes[20261218][sym]
                        if entry in q and cut in q:
                            ratios.append(q[cut][2] / q[entry][0] - 1)
                    mtm = float(np.mean(ratios) * 100) if ratios else None
                trunc_rows.append(dict(
                    asof=cut, take_profit=tp, rows=len(g), included=int(g.included.iloc[0]),
                    pending=pending, status_counts=describe_counts(Counter(g.status)),
                    batch_net_pct=(None if pending else float(g.batch_net_pct.dropna().iloc[0])),
                    pending_mtm_pct=mtm, truncation_match=match))
    pd.DataFrame(trunc_rows).to_csv(args.out / "asof_truncation.csv", index=False)

    # XG3 信号日与成交假设分离
    q = xg3_quotes[20261218]
    entry_day, exit_day = 20261221, 20261223
    sig_closes = {s: db.execute(
        "SELECT close_qfq FROM daily_prices WHERE symbol=? AND date=20261218", (s,)).fetchone()[0]
        for s in symbols}
    gaps, rets, sig_holds, entry_close_rets, highs, lows = [], [], [], [], [], []
    for sym in symbols:
        bars = q[sym]
        sig_close = sig_closes[sym]
        entry_open = bars[entry_day][0]
        exit_close = bars[exit_day][2]
        gaps.append(entry_open / sig_close - 1)
        rets.append(exit_close / entry_open - 1)
        sig_holds.append(exit_close / sig_close - 1)
        entry_close_rets.append(exit_close / bars[entry_day][2] - 1)
        highs.append(max(bars[d][1] for d in (20261222, 20261223)) / entry_open - 1)
        lows.append(min(bars[d][7] for d in (20261222, 20261223)) / entry_open - 1)

    def pct(x):
        return round(float(np.asarray(x).mean() * 100), 4)

    high_sym = symbols[int(np.argmax(highs))]
    tp_count = int(((xg3_df.take_profit == 10) & (xg3_df.status == "止盈")).sum())
    base_rows = xg3_df[xg3_df.take_profit == 0]
    unfilled_count = int((base_rows.status == "未买入").sum())
    suspended_count = int((base_rows.reason == "停牌/无行情").sum())
    exec_rows = [
        ("signal_date", "20261218", "信号日收盘形成名单"),
        ("entry_date", "20261221", "次一交易日开盘买入"),
        ("exit_date", "20261223", "第 3 日收盘退出"),
        ("overnight_gap_mean_pct", f"{pct(gaps):.4f}", "入场开盘相对信号日收盘"),
        ("overnight_gap_median_pct", f"{float(np.median(gaps) * 100):.4f}", ""),
        ("overnight_gap_positive", str(int((np.asarray(gaps) > 0).sum())), "共 50 只"),
        ("overnight_gap_min_pct", f"{float(np.min(gaps) * 100):.4f}", ""),
        ("overnight_gap_max_pct", f"{float(np.max(gaps) * 100):.4f}", ""),
        ("entry_to_exit_gross_mean_pct", f"{pct(rets):.4f}", "开盘买入至第 3 日收盘"),
        ("entry_to_exit_net_mean_pct", f"{pct(rets) - 0.1:.4f}", "扣 0.10 个百分点"),
        ("signal_close_to_exit_gross_mean_pct", f"{pct(sig_holds):.4f}", "假设信号日收盘买入的对照"),
        ("signal_close_to_exit_net_mean_pct", f"{pct(sig_holds) - 0.1:.4f}", "扣 0.10 个百分点"),
        ("entry_close_to_exit_gross_mean_pct", f"{pct(entry_close_rets):.4f}", "入场日收盘至退出日收盘"),
        ("max_high_excursion_mean_pct", f"{pct(highs):.4f}", "第 2、3 日最高价相对入场开盘"),
        ("max_high_excursion_max_pct", f"{float(np.max(highs) * 100):.4f}",
         f"最高 {high_sym} {float(np.max(highs) * 100):.2f}%"),
        ("max_low_excursion_mean_pct", f"{pct(lows):.4f}", "第 2、3 日最低价相对入场开盘（前复权）"),
        ("max_low_excursion_min_pct", f"{float(np.min(lows) * 100):.4f}", ""),
        ("take_profit_triggers", str(tp_count), "止盈组第 2、3 日触及 +10% 笔数"),
        ("unfilled", str(unfilled_count), "基准组未买入笔数（停牌或开盘涨停）"),
        ("suspended", str(suspended_count), "基准组入场日停牌/无行情笔数"),
    ]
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
        if row["sample"] == "legacy_51w":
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
