"""Compare fixed-window W bottoms with confirmed price pivots and gap breakouts."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

from backtest_seven_setups import replay
from backtest_v21 import load_stock, market_calendar


def pivot_breakouts(stock):
    """Two-bar pivot confirmation followed by the first close over its neckline."""
    op, high, low, close = stock["price"].T
    volume = stock["volume"]
    n = len(low)
    positions = np.flatnonzero(
        (low[2:-2] <= low[:-4]) & (low[2:-2] < low[1:-3])
        & (low[2:-2] <= low[3:-1]) & (low[2:-2] <= low[4:])
    ) + 2 if n >= 5 else np.array([], dtype=int)
    average = pd.Series(volume).rolling(5).mean().shift().to_numpy()
    events = {}
    for k, right in enumerate(positions):
        for left in positions[max(0, k - 20):k][::-1]:
            separation = right - left
            if separation > 35:
                break
            if separation < 5 or not .95 <= low[right] / low[left] <= 1.05:
                continue
            between = slice(left + 1, right)
            neck = high[between].max()
            if neck < 1.065 * max(low[left], low[right]):
                continue
            if low[between].min() < .995 * min(low[left], low[right]):
                continue
            for bar in range(right + 2, min(right + 16, n)):
                if low[bar] < .99 * min(low[left], low[right]):
                    break
                if close[bar] <= neck or close[bar-1] > neck:
                    continue
                gap = op[bar] > neck and low[bar] > neck and close[bar] >= op[bar]
                if volume[bar] >= 1.5 * average[bar] and (close[bar] > op[bar] or gap):
                    event = (int(left), int(right), float(neck), bool(op[bar] > neck and low[bar] > neck))
                    if bar not in events or event[2] > events[bar][2]:
                        events[bar] = event
                break
    return events


def hard_tops(stock):
    high = stock["raw"][:, 1]
    cents = np.rint(high * 100).astype(int)
    digit = cents % 10
    old_high = pd.Series(high).rolling(19).max().shift().to_numpy()
    return (high > old_high) & (digit > 0) & (cents % 100 == digit * 11)


def run(db_path, ledger, output, ranking):
    start, end = 20151203, 20261203
    original = pd.read_csv(ledger).query("pattern == 'double_bottom'").assign(case="original")
    eligible_winners = set(pd.read_csv(ranking)["symbol"])
    results, audits = [original], []
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        asof = int(db.execute("SELECT value FROM meta WHERE key='asof_date'").fetchone()[0])
        if asof < end:
            raise ValueError("Database predates the original study cutoff")
        calendar = market_calendar(db, end)
        rows = db.execute("SELECT symbol,code,name,board,active_status FROM stocks WHERE first_date<=? "
                          "AND (last_date>=? OR last_date IS NULL) ORDER BY symbol", (end, start)).fetchall()
        for k, row in enumerate(rows, 1):
            stock = load_stock(db, calendar, row, end, v23=True)
            if stock is None:
                continue
            dates, days = stock["dates"], stock["day"]
            events = pivot_breakouts(stock)
            active = (dates >= start) & ~stock["proxy"] & (np.arange(len(dates)) >= 120)
            active &= pd.Series(stock["amount"]).rolling(20).mean().to_numpy() >= 30_000_000
            tops = hard_tops(stock)
            for case in ("pivots_no_gap", "pivots_with_gap"):
                selected = []
                for bar, event in sorted(events.items()):
                    left, right, neck, gap = event
                    if stock["symbol"] == "sh600354" and dates[bar] == 20260714 and case == "pivots_with_gap":
                        scale = stock["raw"][bar, 3] / stock["price"][bar, 3]
                        audits.append({"symbol": row[0], "signal": dates[bar],
                                       "left_date": dates[left], "right_date": dates[right],
                                       "neck": neck*scale, "gap": gap, "active": bool(active[bar]),
                                       "hard_top": bool(tops[bar])})
                    if not active[bar] or tops[bar]:
                        continue
                    if case == "pivots_no_gap" and gap:
                        continue
                    if selected and days[bar] - days[selected[-1]] < 20:
                        continue
                    selected.append(bar)
                if selected:
                    results.append(replay(stock, np.array(selected), tops, calendar).assign(case=case))
            if k % 1000 == 0:
                print(f"{k}/{len(rows)}", flush=True)
    trades = pd.concat(results, ignore_index=True)
    assert not trades.duplicated(["case", "symbol", "signal"]).any()
    assert trades.signal.lt(trades.entry).all()
    ranges = {"full": (start, end), "development": (start, 20231231),
              "holdout": (20240101, end), "bull": (20240924, 20260630)}
    metrics = []
    for case, group in trades.groupby("case"):
        for period, (first, last) in ranges.items():
            subset = group[group.signal.between(first, last)]
            for h in (5, 10, 20):
                outcome = subset[f"r{h}"].dropna()
                metrics.append({"case": case, "period": period, "horizon": h,
                                "symbols": subset.symbol.nunique(), "entries": len(subset),
                                "closed": len(outcome), "win": outcome.gt(0).mean(),
                                "mean": outcome.mean(), "median": outcome.median(),
                                "top500_symbols": subset[subset.symbol.isin(eligible_winners)].symbol.nunique()})
    output.mkdir(parents=True, exist_ok=True)
    summary = pd.DataFrame(metrics)
    summary.to_csv(output / "summary.csv", encoding="utf-8-sig", index=False)
    trades.to_csv(output / "trades.csv", encoding="utf-8-sig", index=False)
    pd.DataFrame(audits).to_csv(output / "dunhuang.csv", encoding="utf-8-sig", index=False)
    print(summary.query("horizon==20").to_string(index=False))
    print(audits)
    print(trades.query("symbol=='sh600354' and signal==20260714").to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("db", "ledger", "output", "ranking"):
        parser.add_argument("--"+key, type=Path, required=True)
    args = parser.parse_args()
    run(args.db, args.ledger, args.output, args.ranking)
