"""Expand the seven-setup trade ledger to every stock and every setup."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

import pandas as pd

PATTERNS = {
    "box": "箱体突破", "cup_handle": "杯柄", "flag": "旗形",
    "golden_pit": "黄金坑", "ma_expansion": "均线发散",
    "head_shoulders": "头肩底", "double_bottom": "W底", "island": "岛形反转",
}


def export(db_path, directory, start, end):
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        coverage = pd.read_sql_query(
            """SELECT s.symbol, s.code, s.name, s.board, MIN(p.date) AS first_bar,
                      MAX(p.date) AS last_bar, COUNT(*) AS raw_bars
               FROM stocks AS s JOIN daily_prices AS p ON p.symbol=s.symbol
               WHERE p.date BETWEEN ? AND ?
               GROUP BY s.symbol ORDER BY s.symbol""", db, params=(start, end),
        )
    original = pd.read_csv(directory / "trades.csv")
    if not original.symbol.isin(coverage.symbol).all() or not original.pattern.isin(PATTERNS).all():
        raise ValueError("Trade ledger and coverage differ")
    keys = ["symbol", "pattern"]
    trades = original.copy()
    metrics = {"entries": ("entry", "size")}
    for n in (5, 10, 20):
        column = f"r{n}"
        trades[f"positive_{n}"] = trades[column].gt(0).where(trades[column].notna())
        metrics.update({
            f"closed_{n}": (column, "count"), f"win_rate_{n}": (f"positive_{n}", "mean"),
            f"mean_return_{n}": (column, "mean"), f"median_return_{n}": (column, "median"),
        })
    outcomes = trades.groupby(keys).agg(**metrics).reset_index()
    detail = coverage.merge(pd.DataFrame(PATTERNS.items(), columns=["pattern", "setup"]), how="cross")
    detail = detail.merge(outcomes, on=keys, how="left", validate="one_to_one")
    count_columns = ["entries", "closed_5", "closed_10", "closed_20"]
    detail[count_columns] = detail[count_columns].fillna(0).astype(int)
    if len(detail) != len(coverage) * len(PATTERNS) or detail.entries.sum() != len(original):
        raise ValueError("Stock or entry coverage differs")
    for n in (5, 10, 20):
        if detail[f"closed_{n}"].sum() != original[f"r{n}"].count():
            raise ValueError(f"Closed trade counts differ for {n} sessions")
    detail.to_csv(directory / "逐股逐形态.csv", index=False, encoding="utf-8-sig")
    summary = detail.groupby("symbol").agg(
        entries=("entries", "sum"), patterns_with_entry=("entries", lambda x: x.gt(0).sum()),
        closed_5=("closed_5", "sum"), closed_10=("closed_10", "sum"), closed_20=("closed_20", "sum"),
    ).reset_index()
    coverage = coverage.merge(summary, on="symbol", validate="one_to_one")
    coverage.to_csv(directory / "逐股覆盖.csv", index=False, encoding="utf-8-sig")
    print(f"stocks={len(coverage)} rows={len(detail)} entered={coverage.entries.gt(0).sum()} "
          f"zero_entries={coverage.entries.eq(0).sum()} entries={detail.entries.sum()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--start", type=int, default=20151203)
    parser.add_argument("--end", type=int, default=20261203)
    args = parser.parse_args()
    export(args.db, args.directory, args.start, args.end)
