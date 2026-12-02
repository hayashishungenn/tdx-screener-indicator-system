"""Retest locally archived entry formulas with V2.3 portfolio execution."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3

import numpy as np
import pandas as pd

from backtest_trend_candidates import coverage, trade_summary
from backtest_v21 import BSE_OPEN, ROOT, entries, evaluate_batch, evaluate_formula, exits, load_stock, market_calendar
from backtest_v22_portfolio import Prices, nav_metrics, simulate
from backtest_v23_portfolio import CORE, PRICE_TOPS, price_top_exit_dates
from tdx_engine import build_func_table, to_arr


SOURCES = {
    "07_online_batch2_11year_analysis.md": ("XG_BIAS3", "XG_JYCY", "XG_JPD", "XG_B60"),
    "08_arena_github_kaggle_vs_mine.md": ("XG_BBANDRSI", "XG_WQ101", "XG_ATR_PANIC"),
}
EXTERNAL = tuple(name for names in SOURCES.values() for name in names)
BULL = (20240924, 20260630)


def baseline_orders(ledger):
    filled = ledger[ledger.entry_state.eq("filled")]
    core = filled[filled.strategy.isin(CORE)]
    branches = filled[filled.strategy.eq("XG1:S_B3")]
    keys = ["symbol", "signal_date", "entry_date"]
    ranks = ["bias_value", "signal_amount"]
    ranked_branches = branches.drop(columns=ranks).merge(
        core.loc[core.strategy.eq("XG1"), keys + ranks], on=keys, how="left", validate="one_to_one",
    )
    if ranked_branches[ranks].isna().any().any():
        raise ValueError("A filled S_B3 branch is missing its parent XG1 rank")
    return pd.concat([core, ranked_branches], ignore_index=True)


def archived_formulas():
    result = {}
    for filename, names in SOURCES.items():
        path = ROOT / "reports" / filename
        blocks = re.findall(r"```pascal\s+(.*?)```", path.read_text(encoding="utf-8"), re.S)
        for name in names:
            source, = (block for block in blocks if re.search(rf"^{name}:", block, re.M))
            result[name] = path, source
    return result


def external_signals(batch, formulas):
    shape = (max(len(stock["dates"]) for stock in batch), len(batch))

    def pack(values):
        array = np.full(shape, np.nan)
        for col, data in enumerate(values):
            array[:len(data), col] = data
        return array

    base = {key: pack(stock["price"][:, index] for stock in batch)
            for index, key in enumerate(("O", "H", "L", "C"))}
    base.update(V=pack(stock["volume"] / 100 for stock in batch),
                AMOUNT=pack(stock["amount"] for stock in batch))
    base["VOL"] = base["V"]
    funcs = build_func_table(shape, [stock["code"] for stock in batch],
                             [stock["name"] or "" for stock in batch],
                             pack(stock["age"] + 1 for stock in batch))
    proxy = pack(stock["proxy"] for stock in batch)
    funcs["NAMELIKE"] = lambda prefix: proxy if prefix == "ST" else np.zeros(shape)
    funcs["SMA"] = lambda x, n, m: pd.DataFrame(to_arr(x, shape)).ewm(
        alpha=m / n, adjust=False, ignore_na=True).mean().to_numpy()
    masks = {}
    for name, (path, source) in formulas.items():
        env, _ = evaluate_formula(path, base, funcs, shape, source=source)
        masks[name] = env[name] > 0
    return masks


def execution(stock, calendar, buy, chart_dates, top_dates):
    after = np.searchsorted(chart_dates, stock["dates"][buy])
    next_chart = np.r_[np.searchsorted(calendar, chart_dates) + 1, len(calendar)]
    chart_exit = exits(stock, np.minimum(next_chart[after], stock["day"][buy] + 60), len(calendar) - 1)
    chart_exit = np.where(chart_exit >= 0, stock["dates"][chart_exit], np.nan)
    top_exit = price_top_exit_dates(stock, calendar, stock["dates"][buy], top_dates)
    sell = np.fmin(top_exit, chart_exit)
    return chart_exit, sell, sell == top_exit


def run(args):
    metadata = json.loads((args.events.parent / "run.json").read_text(encoding="utf-8"))
    if metadata["formula_version"] != "2.3":
        raise ValueError("Expected a V2.3 event ledger")
    start, end = metadata["start"], metadata["end"]
    windows = {"全期": (start, end), "2015–2020": (start, 20201231),
               "2021–2023": (20210101, 20231231), "2024至今": (20240101, end),
               "指定牛市": BULL, "牛市后": (20260701, end)}
    ledger = pd.read_csv(args.events, usecols=["strategy", "symbol", "signal_date", "entry_date",
                                              "entry_state", "sell_def_exit", "bias_value", "signal_amount"])
    baseline = baseline_orders(ledger)
    baseline_groups = dict(tuple(baseline.groupby("symbol")))
    winners = pd.read_csv(args.winners, usecols=["symbol", "first_double"])
    if len(winners) != 500 or not winners.symbol.is_unique:
        raise ValueError("Expected 500 unique bull-market stocks")
    formulas = archived_formulas()
    chart, = (ROOT / "formulas").glob("01_*.txt")
    args.output.mkdir(parents=True, exist_ok=True)

    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        if end != int(db.execute("SELECT value FROM meta WHERE key='asof_date'").fetchone()[0]):
            raise ValueError("Stockdata and ledger end dates differ")
        calendar = market_calendar(db, end)
        identities = db.execute(
            "SELECT symbol,code,name,board,active_status FROM stocks WHERE first_date<=? "
            "AND (last_date>=? OR last_date IS NULL) ORDER BY symbol", (end, start),
        ).fetchall()
        parts, coverage_parts = [], []
        symbols, bars, checked = 0, 0, 0
        for offset in range(0, len(identities), 96):
            batch = [load_stock(db, calendar, identity, end, v23=True)
                     for identity in identities[offset:offset + 96]]
            batch = [stock for stock in batch if stock is not None]
            if not batch:
                continue
            masks = external_signals(batch, formulas)
            chart_output = evaluate_batch(batch, [chart], v23=True)
            for col, stock in enumerate(batch):
                symbol, dates = stock["symbol"], stock["dates"]
                active = dates >= (max(start, BSE_OPEN) if stock["board"] == "BSE" else start)
                if not active.any():
                    continue
                symbols += 1
                bars += int(active.sum())
                close = pd.Series(stock["price"][:, 3])
                bias = sum(close / close.rolling(period).mean() - 1 for period in (6, 24, 32)) / 3 * 100
                chart_mask = np.logical_or.reduce([chart_output[key][:len(dates), col] > 0
                                                    for key in ("SELL_HOT", "SELL_DIV", "SELL_BRK", "SELL_DEF")])
                top_mask = np.logical_or.reduce([chart_output[key][:len(dates), col] > 0 for key in PRICE_TOPS])
                chart_days, top_days = dates[chart_mask & active], dates[top_mask & active]
                group = None
                if symbol in baseline_groups:
                    group = baseline_groups[symbol]
                    buy = np.searchsorted(dates, group.entry_date)
                    np.testing.assert_array_equal(dates[buy], group.entry_date)
                    chart_exit, sell, blocked = execution(stock, calendar, buy, chart_days, top_days)
                    core = group.strategy.isin(CORE)
                    np.testing.assert_array_equal(chart_exit[core], group.loc[core, "sell_def_exit"])
                    checked += int(core.sum())
                    group = group.assign(sell_any_exit=sell, block_reentry_on_exit=blocked)
                    parts.append(group)
                if stock["board"] == "BSE":
                    continue
                eligible = active & (stock["amount"] >= 30_000_000) & ~stock["proxy"]
                selected = {name: masks[name][:len(dates), col] & eligible for name in EXTERNAL}
                confirmed = np.flatnonzero(np.logical_or.reduce(list(selected.values())))
                if group is not None:
                    signal_positions = np.searchsorted(dates, group.signal_date)
                    days = stock["day"][signal_positions]
                    confirm_days = stock["day"][confirmed]
                    recent = np.searchsorted(confirm_days, days, side="right") > np.searchsorted(confirm_days, days - 4)
                    parts.append(group[recent & group.strategy.isin(CORE)].assign(strategy="双核加确认"))
                for name, mask in selected.items():
                    signal = np.flatnonzero(mask)
                    if not signal.size:
                        continue
                    buy, filled, _ = entries(stock, signal)
                    indices, buy = signal[filled], buy[filled]
                    _, sell, blocked = execution(stock, calendar, buy, chart_days, top_days)
                    parts.append(pd.DataFrame({"strategy": name, "symbol": symbol, "signal_date": dates[indices],
                                               "entry_date": dates[buy], "bias_value": bias.iloc[indices].to_numpy(),
                                               "signal_amount": stock["amount"][indices], "sell_any_exit": sell,
                                               "block_reentry_on_exit": blocked}))
                    coverage_parts.append({"strategy": name, "signals": len(signal), "executable": len(buy)})
            if offset % 960 == 0:
                print(f"Scanned {symbols}/{len(identities)} stocks", flush=True)

        if (symbols, bars) != (metadata["symbols"], metadata["bars"]):
            raise ValueError("Stockdata coverage differs from the baseline ledger")
        if checked != baseline.strategy.isin(CORE).sum():
            raise ValueError("Incomplete baseline replay")
        orders = pd.concat(parts, ignore_index=True)
        prices = Prices(db, calendar, end)
        specs = {"现行双核": CORE, "双核内神眼": ("XG1:S_B3",), **{key: (key,) for key in EXTERNAL},
                 "双核加确认": ("双核加确认",), "外部七式合并": EXTERNAL}
        rows, fills_all = [], []
        for window, (first, last) in windows.items():
            dates = calendar[(calendar >= first) & (calendar <= last)]
            local = orders[orders.signal_date.between(first, last) & orders.entry_date.le(last)]
            for name, sources in specs.items():
                frame = local[local.strategy.isin(sources)]
                nav, fills = simulate(prices, dates, frame, 10, "deepest")
                row = {"window": window, "strategy": name, **nav_metrics(nav), **trade_summary(fills),
                       "avg_utilization": nav.utilization.mean(), "open_positions": nav.positions.iloc[-1]}
                if window == "指定牛市":
                    row.update(coverage(frame, winners, "entry_date"))
                    row["top500_portfolio_hit"] = fills.loc[fills.symbol.isin(winners.symbol), "symbol"].nunique()
                rows.append(row)
                fills_all.append(fills.assign(window=window, strategy=name))
            print(f"Simulated {window}: {len(dates)} sessions", flush=True)

    pd.DataFrame(rows).to_csv(args.output / "portfolio_summary.csv", index=False, encoding="utf-8-sig")
    pd.concat(fills_all, ignore_index=True).to_csv(args.output / "portfolio_trades.csv.gz", index=False)
    pd.DataFrame(coverage_parts).groupby("strategy").sum().to_csv(args.output / "signal_counts.csv")
    (args.output / "run.json").write_text(json.dumps({"start": start, "end": end, "symbols": symbols,
                                                       "bars": bars, "baseline_exits_checked": checked}), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("db", "events", "winners", "output"):
        parser.add_argument(f"--{argument}", type=Path, required=True)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
