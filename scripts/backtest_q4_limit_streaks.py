"""Rank Q4 consecutive limit-up closes and measure early signal coverage."""

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

from backtest_v21 import market_calendar, market_limits, rescale_prices


START = 20160101
WARMUP = 20150101
END = 20261201
STRATEGIES = ("V2.3双核", "旧版XG3", "A2主力进场", "趋势突破", "量价确认")


def streak_return(adjusted, last, quarter_first):
    """Return from the close before quarter_first to the run's last close."""
    if quarter_first <= 0:
        return np.nan
    return adjusted[last, 3] / adjusted[quarter_first - 1, 3] - 1


def find_streaks(calendar, dates, sealed):
    """Group consecutive market sessions, retaining runs that overlap a quarter."""
    idx = np.flatnonzero(sealed)
    session = np.searchsorted(calendar, dates[idx])
    segments = np.split(idx, np.flatnonzero(np.diff(session) != 1) + 1)
    for segment in segments:
        q4 = segment[(dates[segment] >= START) & (dates[segment] // 100 % 100 >= 10)]
        if len(q4) >= 3:
            for quarter in np.split(q4, np.flatnonzero(np.diff(dates[q4] // 10000)) + 1):
                if len(quarter) >= 3:
                    yield segment, quarter


def scan(db, calendar):
    universe = db.execute(
        """SELECT symbol,code,name,board FROM stocks
           WHERE first_date<=? AND last_date>=? ORDER BY symbol""",
        (END, START),
    ).fetchall()
    rows = []
    for symbol, code, name, board in universe:
        bars = db.execute(
            """SELECT date,open_raw,high_raw,low_raw,close_raw FROM daily_prices
               WHERE symbol=? AND date BETWEEN ? AND ? AND amount_yuan>0 AND volume_shares>0
               AND low_raw>0 AND low_raw<=min(open_raw,close_raw)
               AND high_raw>=max(open_raw,close_raw) ORDER BY date""",
            (symbol, WARMUP, END),
        ).fetchall()
        if not bars:
            continue
        data = np.asarray(bars)
        dates, cents = data[:, 0], data[:, 1:]
        age_offset = db.execute(
            "SELECT count(*) FROM daily_prices WHERE symbol=? AND date<?",
            (symbol, WARMUP),
        ).fetchone()[0]
        actions = db.execute(
            """SELECT date,m_factor,c_amount FROM adjust_events WHERE symbol=? AND date BETWEEN ? AND ?
               ORDER BY date,source,seq""", (symbol, WARMUP, END)
        ).fetchall()
        raw = cents / 100
        adjusted, reference, invalid = rescale_prices(raw, dates, actions)
        if invalid:
            raise ValueError(f"Invalid corporate-action reference for {symbol}")
        age = age_offset + np.arange(len(raw))
        _, no_limit, band, up, _ = market_limits(raw, reference, dates, board, age)
        # Exclude rules-inferred 5% ST and listing runs from the tradable comparison.
        one_price = cents[:, 1] == cents[:, 2]
        sealed = (cents[:, 3] == up) & (cents[:, 3] == cents[:, 1]) & ~no_limit
        sealed &= (age >= 40) & (band >= 10)
        if not sealed.any():
            continue
        for run, quarter in find_streaks(calendar, dates, sealed):
            first, quarter_first, last = run[0], quarter[0], quarter[-1]
            non_one = int((~one_price[quarter]).sum())
            run_return = streak_return(adjusted, last, quarter_first)
            rows.append({
                "year": int(dates[quarter_first] // 10000), "symbol": symbol, "code": code,
                "name": name, "board": board, "boards": len(quarter),
                "non_one_price": non_one, "first": int(dates[first]),
                "second": int(dates[run[1]]), "third": int(dates[run[2]]),
                "quarter_first": int(dates[quarter_first]), "last": int(dates[last]),
                "observed_full_run": len(run),
                "continues_at_snapshot": bool(dates[run[-1]] == END),
                "streak_return": run_return,
            })
    return pd.DataFrame(rows)


def read_signals(args):
    fields = ["strategy", "symbol", "signal_date", "entry_date"]
    v23 = pd.read_csv(args.v23, usecols=fields)
    v21 = pd.read_csv(args.v21, usecols=fields)
    trend = pd.read_csv(args.trend)
    sources = {
        "V2.3双核": v23[v23.strategy.isin(["XG1", "XG2"])],
        "旧版XG3": v21[v21.strategy.eq("XG3")],
        "A2主力进场": v23[v23.strategy.eq("量价●主力进场")],
        "趋势突破": trend[trend["趋势突破"]],
        "量价确认": trend[trend["量价确认"]],
    }
    for strategy, events in sources.items():
        if events.empty:
            raise ValueError(f"Missing event stream for {strategy}")
    return {strategy: {symbol: frame for symbol, frame in events.groupby("symbol")}
            for strategy, events in sources.items()}


def signal_checks(runs, calendar, signal_groups):
    data = []
    for run in runs.itertuples(index=False):
        first_idx = np.searchsorted(calendar, run.first)
        lookback = calendar[max(0, first_idx - 20)]
        for strategy, groups in signal_groups.items():
            all_events = groups.get(run.symbol)
            if all_events is None:
                early = pd.DataFrame(columns=["signal_date", "entry_date"])
            else:
                early = all_events[all_events.signal_date.between(lookback, run.second)]
            pre = early[early.signal_date.lt(run.first)]
            launch = early[early.signal_date.ge(run.first)]
            traded = early[early.entry_date.le(run.third)]
            data.append({
                "year": run.year, "rank": run.rank, "symbol": run.symbol, "name": run.name,
                "strategy": strategy, "first": run.first, "boards": run.boards,
                "pre_signal": pre.signal_date.min(), "first_or_second_signal": launch.signal_date.min(),
                "first_entry_by_third": traded.entry_date.min(),
                "before_first_entry": traded.entry_date.lt(run.first).any(),
                "on_first_to_third_entry": traded.entry_date.ge(run.first).any(),
            })
    return pd.DataFrame(data)


def run(args):
    args.output.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        cal = market_calendar(db, END)
        if cal[-1] != END:
            raise ValueError("Expected market data through 2026-12-01")
        all_runs = scan(db, cal)
    all_runs.to_csv(args.output / "all_q4_streaks_3plus.csv", index=False, encoding="utf-8-sig")
    ranked = all_runs[all_runs.non_one_price.ge(2)].sort_values(
        ["year", "boards", "streak_return", "first", "symbol"],
        ascending=[True, False, False, True, True],
    ).drop_duplicates(["year", "symbol"])
    ranked = ranked.groupby("year", sort=False).head(10).copy()
    ranked.insert(1, "rank", ranked.groupby("year").cumcount() + 1)
    ranked.to_csv(args.output / "annual_top10.csv", index=False, encoding="utf-8-sig")
    details = signal_checks(ranked, cal, read_signals(args))
    for column in ("pre_signal", "first_or_second_signal", "first_entry_by_third"):
        details[column] = details[column].astype("Int64")
    details.to_csv(args.output / "annual_top10_signals.csv", index=False, encoding="utf-8-sig")
    details["pre_hit"] = details.pre_signal.notna()
    details["start_hit"] = details.first_or_second_signal.notna()
    details["any_hit"] = details.pre_hit | details.start_hit
    details["any_entry"] = details.first_entry_by_third.notna()
    counts = details.groupby(["year", "strategy"], sort=False).agg(
        stocks=("symbol", "size"), pre_hit=("pre_hit", "sum"), start_hit=("start_hit", "sum"),
        any_hit=("any_hit", "sum"), any_entry=("any_entry", "sum"),
        before_first_entry=("before_first_entry", "sum"),
        on_first_to_third_entry=("on_first_to_third_entry", "sum"),
    )
    counts.to_csv(args.output / "annual_top10_summary.csv", encoding="utf-8-sig")
    if ranked["year"].nunique() != 11 or len(details) != len(ranked) * len(STRATEGIES):
        raise ValueError("Unexpected count of ranked years or signal checks")
    print(ranked[ranked["rank"].eq(1)].to_string(index=False), flush=True)
    print(counts.groupby("strategy").sum().to_string(), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("db", "v23", "v21", "trend", "output"):
        parser.add_argument(f"--{field}", type=Path, required=True)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
