"""Summarize chart setups on the original bull-market top 500."""
import argparse
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

from backtest_seven_setups import replay, setups
from backtest_v21 import load_stock, market_calendar
from export_seven_setups_by_stock import PATTERNS


def run(db_path, ranking, ledger, output):
    winners = pd.read_csv(ranking).loc[:, ["rank", "symbol", "name", "board", "bull_return", "first_double"]]
    if len(winners) != 500 or winners.symbol.nunique() != 500 or set(winners["rank"]) != set(range(1, 501)):
        raise ValueError("Original top-500 ranking does not contain 500 distinct stocks")
    historical = pd.read_csv(ledger).merge(winners[["symbol", "rank", "first_double"]], on="symbol")
    first, last = 20240924, 20260630
    bull = historical[historical.signal.ge(first) & historical.entry.le(last)].copy()
    pieces = []
    with sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        calendar = market_calendar(db, last)
        for symbol, group in bull.groupby("symbol"):
            identity = db.execute("SELECT symbol,code,name,board,active_status FROM stocks WHERE symbol=?",
                                  (symbol,)).fetchone()
            stock = load_stock(db, calendar, identity, last, v23=True)
            _, hard_top = setups(stock)
            for pattern, same_setup in group.groupby("pattern"):
                offsets = np.searchsorted(stock["dates"], same_setup.signal.to_numpy())
                np.testing.assert_array_equal(stock["dates"][offsets], same_setup.signal.to_numpy())
                trades = replay(stock, offsets, hard_top, calendar).assign(pattern=pattern)
                np.testing.assert_array_equal(trades.entry, same_setup.entry)
                pieces.append(trades)
    bull = pd.concat(pieces).merge(winners[["symbol", "rank", "first_double"]], on="symbol")
    for frame in (historical, bull):
        frame["early"] = frame.entry.lt(frame.first_double)
    if not bull.symbol.isin(winners.symbol).all():
        raise ValueError("Bull ledger contains an out-of-universe stock")
    stats, details = [], []
    for period, frame in (("11year", historical), ("bull", bull)):
        for scope, subset, total in (
            ("all", frame, 500),
            ("main_chinext", frame[frame.board.isin(["SH_MAIN", "SZ_MAIN", "CHINEXT"])],
             winners.board.isin(["SH_MAIN", "SZ_MAIN", "CHINEXT"]).sum()),
        ):
            for pattern in ["any", *PATTERNS]:
                group = subset if pattern == "any" else subset[subset.pattern.eq(pattern)]
                for n in (5, 10, 20):
                    ret = group[f"r{n}"].dropna()
                    stats.append(dict(period=period, scope=scope, pattern=pattern, horizon=n,
                                      universe=total, covered=group.symbol.nunique(),
                                      early=(group[group.early].symbol.nunique() if period=="bull" else np.nan),
                                      entries=len(group), closed=len(ret), win=ret.gt(0).mean(),
                                      mean=ret.mean(), median=ret.median()))
        for symbol, group in frame.groupby("symbol"):
            detail = {"symbol": symbol, "period": period, "first_entry": group.entry.min(),
                      "entries": len(group)}
            for pattern in PATTERNS:
                matching = group[group.pattern.eq(pattern)]
                detail[pattern+"_entries"] = len(matching)
                detail[pattern+"_first_entry"] = matching.entry.min()
                detail[pattern+"_early"] = bool(matching.early.any()) if period=="bull" else np.nan
            details.append(detail)
    summary = pd.DataFrame(stats)
    detail = winners.merge(pd.DataFrame({"period": ["11year", "bull"]}), how="cross")
    detail = detail.merge(pd.DataFrame(details), on=["symbol", "period"], how="left", validate="one_to_one")
    counts = ["entries", *(p+"_entries" for p in PATTERNS)]
    detail[counts] = detail[counts].fillna(0).astype(int)
    assert len(detail) == 1000
    for period, frame in (("11year", historical), ("bull", bull)):
        assert detail.loc[detail.period.eq(period), "entries"].sum() == len(frame)
    output.mkdir(parents=True, exist_ok=True)
    summary.to_csv(output/"summary.csv", index=False, encoding="utf-8-sig")
    detail.to_csv(output/"top500_detail.csv", index=False, encoding="utf-8-sig")
    pd.concat([historical.assign(period="11year"), bull.assign(period="bull")]).to_csv(
        output/"trades.csv", index=False, encoding="utf-8-sig")
    print(summary.query("horizon==20 and (scope=='all' or pattern=='any')").to_string(index=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("db", "ranking", "ledger", "output"):
        parser.add_argument("--"+option, required=True, type=Path)
    args = parser.parse_args()
    run(args.db, args.ranking, args.ledger, args.output)
