"""Run V2.3 ablations on the offline event ledger using the V2.2 cash model."""

import argparse
import json
from pathlib import Path
import sqlite3

import pandas as pd

from backtest_v21 import market_calendar
from backtest_v22_portfolio import INITIAL_CASH, Prices, nav_metrics, simulate


# Each row chooses the signals available at the close, holding capacity, rank, and exit rule.
CORE = ("XG1", "XG2")
SCENARIOS = (
    ("v22", CORE, ":v22", 5, "deepest", "sell_any"),
    ("v22_moderate", CORE, ":v22", 5, "moderate", "sell_any"),
    ("v22_high_amount", CORE, ":v22", 5, "high_amount", "sell_any"),
    ("v22_own_defense", CORE, ":v22", 5, "deepest", "sell_own_def"),
    ("v22_pct08", CORE, ":v22", 5, "deepest", "sell_pct08"),
    ("v22_10", CORE, ":v22", 10, "deepest", "sell_any"),
    ("profit_only", CORE, ":profit", 5, "deepest", "sell_any"),
    ("crash_only", CORE, ":crash", 5, "deepest", "sell_any"),
    ("positive_amount_high", CORE, ":profit_amount", 5, "high_amount", "sell_any"),
    ("v23_entries", CORE, "", 5, "deepest", "sell_any"),
    ("v23_entries_10", CORE, "", 10, "deepest", "sell_any"),
    ("v23_chart", CORE, "", 5, "deepest", "sell_def"),
    ("v23_chart_10", CORE, "", 10, "deepest", "sell_def"),
    ("v23_own_defense", CORE, "", 5, "deepest", "sell_own_def"),
    ("v23_moderate", CORE, "", 5, "moderate", "sell_def"),
    ("v23_moderate_10", CORE, "", 10, "moderate", "sell_def"),
    ("v23_high_amount", CORE, "", 5, "high_amount", "sell_def"),
    ("v23_high_amount_no_stop", CORE, "", 5, "high_amount", "sell_any"),
    ("v23_high_amount_10_no_stop", CORE, "", 10, "high_amount", "sell_any"),
    ("v23_high_amount_pct10", CORE, "", 5, "high_amount", "sell_pct10"),
    ("xg1_v23_moderate", ("XG1",), "", 5, "moderate", "sell_def"),
    ("xg1_v23_high_amount_pct10", ("XG1",), "", 5, "high_amount", "sell_pct10"),
    ("xg2_v23_moderate", ("XG2",), "", 5, "moderate", "sell_def"),
)


def summarize_signals(ledger, recent_start):
    weighting, filters = [], []
    for strategy, group in ledger.groupby("strategy"):
        for window, subset in (("full", group), ("last12", group[group["signal_date"] >= recent_start])):
            sample = subset.dropna(subset=["r20"])
            excess = sample["r20"] - sample["benchmark20"]
            daily = sample.assign(excess=excess).groupby("signal_date")
            count = daily.size()
            weighting.append({
                "strategy": strategy, "window": window, "signal_dates": len(count),
                "daily_mean_20": daily["r20"].mean().mean(),
                "daily_excess_20": daily["excess"].mean().mean(),
                "top10_share": count.nlargest(10).sum() / len(sample) if len(sample) else None,
            })
        floor = group["bias_value"] >= -32
        fewer_drops = group["sharp_drops_10"] < 3
        net = group["profit_value"] > 0
        growth = group["profit_yoy"] > 0
        filters.append({
            "strategy": strategy, "signals": len(group), "pass_profit": (net & growth).sum(),
            "pass_crash": (floor & fewer_drops).sum(), "fail_floor": (~floor).sum(),
            "fail_drops": (~fewer_drops).sum(), "fail_both_price_rules": (~floor & ~fewer_drops).sum(),
            "pass_both": (net & growth & floor & fewer_drops).sum(),
        })
    return pd.DataFrame(weighting), pd.DataFrame(filters)


def run(args):
    meta = json.loads((args.events.parent / "run.json").read_text(encoding="utf-8"))
    if meta["formula_version"] != "2.3":
        raise ValueError("The event ledger must come from the V2.3 scanner")
    start, end = meta["start"], meta["end"]
    if not start <= args.recent_start < end:
        raise ValueError("Recent start must be within the event window and before the last date")
    exits = {f"{scene[-1]}_exit" for scene in SCENARIOS}
    allowed = {core + scene[2] for scene in SCENARIOS for core in scene[1]}
    columns = ["strategy", "symbol", "signal_date", "entry_date", "entry_state", "bias_value",
               "signal_amount", "r20", "benchmark20", "profit_value", "profit_yoy", "sharp_drops_10",
               *sorted(exits)]
    chunks = pd.read_csv(args.events, usecols=columns, chunksize=100_000)
    ledger = pd.concat((chunk[chunk["strategy"].isin(allowed)] for chunk in chunks), ignore_index=True)
    weighting, filters = summarize_signals(ledger, args.recent_start)
    orders = ledger[ledger["entry_state"].eq("filled")]
    with sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True) as db:
        calendar = market_calendar(db, end)
        prices = Prices(db, calendar, end)
        market = pd.read_sql_query(
            "SELECT date, close_raw FROM index_daily WHERE symbol='sh000300' AND date BETWEEN ? AND ?",
            db, params=(start, end),
        ).set_index("date")["close_raw"]
        tables, all_nav, all_fills = [], [], []
        for window, since in (("full", start), ("last12_cold", args.recent_start)):
            dates = calendar[calendar >= since]
            benchmark = market.loc[dates]
            nav = pd.DataFrame({"date": dates, "equity": INITIAL_CASH * benchmark.to_numpy() / benchmark.iloc[0]})
            key = {"strategy": "CSI300_price", "window": window}
            tables.append({**key, **nav_metrics(nav)})
            all_nav.append(nav.assign(**key))
            for name, cores, suffix, slots, rank, exit_policy in SCENARIOS:
                sources = [core + suffix for core in cores]
                selected = orders[orders["strategy"].isin(sources) & (orders["signal_date"] >= since)]
                candidates = selected.assign(sell_any_exit=selected[f"{exit_policy}_exit"])
                nav, fills = simulate(prices, dates, candidates, slots, rank)
                returns = fills["return"].dropna()
                losses = returns[returns < 0]
                key = {"strategy": name, "window": window, "slots": slots, "rank": rank, "exit_policy": exit_policy}
                tables.append({
                    **key, **nav_metrics(nav), "completed": len(returns), "open_positions": nav["positions"].iloc[-1],
                    "trade_win_rate": (returns > 0).mean(), "trade_mean_return": returns.mean(),
                    "profit_factor": returns[returns > 0].sum() / -losses.sum() if len(losses) else None,
                    "avg_utilization": nav["utilization"].mean(),
                })
                all_nav.append(nav.assign(**key))
                all_fills.append(fills.assign(**key))
    args.output.mkdir(parents=True, exist_ok=True)
    for name, frame in (
        ("portfolio_summary.csv", pd.DataFrame(tables)),
        ("portfolio_nav.csv", pd.concat(all_nav, ignore_index=True)),
        ("portfolio_trades.csv", pd.concat(all_fills, ignore_index=True)),
        ("signal_day_weighting.csv", weighting),
        ("filter_attribution.csv", filters),
    ):
        frame.to_csv(args.output / name, index=False, encoding="utf-8-sig", float_format="%.10g")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--recent-start", type=int, default=20251201)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
