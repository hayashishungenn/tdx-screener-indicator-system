"""Daily-bar replay of seven chart setups, with W and head-and-shoulders separated."""

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

from backtest_v21 import entries, exits, load_stock, market_calendar


def setups(stock):
    """Calculate close-confirmed signals using trailing windows only."""
    op, hi, lo, close = map(pd.Series, stock["price"].T)
    volume = pd.Series(stock["volume"])
    avg_vol = volume.rolling(5).mean().shift()
    up = (close > op) & (volume >= 1.5 * avg_vol)
    ma = {n: close.rolling(n).mean() for n in (5, 10, 20, 60)}
    results = {}

    for n in (20, 40, 60):
        ceiling = hi.shift().rolling(n).max()
        floor = lo.shift().rolling(n).min()
        width = ceiling / floor - 1
        box = (width <= .15) & (close > ceiling) & (close / op >= 1.03) & up
        box &= avg_vol <= .8 * volume.shift(6).rolling(n - 5).mean()
        box &= ceiling >= .85 * hi.shift().rolling(120).max()
        retest = box.shift(fill_value=False) & (close >= ceiling.shift())
        retest &= lo.between(.98 * ceiling.shift(), 1.02 * ceiling.shift())
        results[f"box_{n}"] = retest

    # Cup uses two rims separated by a trough and a narrower five-bar handle.
    left = hi.shift(36).rolling(15).max()
    trough = lo.shift(16).rolling(20).min()
    right = hi.shift(6).rolling(10).max()
    cup_depth = 1 - trough / left
    handle_top = hi.shift().rolling(5).max()
    handle_low = lo.shift().rolling(5).min()
    cup = cup_depth.between(.15, .30) & right.between(.95 * left, 1.05 * left)
    cup &= lo.shift(19).rolling(12).quantile(.4) <= trough * 1.04
    cup &= ((right - handle_low) / left).between(.015, cup_depth / 3)
    cup &= avg_vol <= .8 * volume.shift(6).rolling(10).mean()
    results["cup_handle"] = cup & up & (close > handle_top) & (close.shift() <= handle_top)

    flag = pd.Series(False, index=close.index)
    for n in range(3, 9):
        pole = close.shift(n + 1) / close.shift(n + 11) - 1
        pull_low = lo.shift().rolling(n).min()
        pull_volume = volume.shift().rolling(n).mean()
        pull = (pole >= .15) & (close.shift() < hi.shift(n + 1))
        pull &= pull_low >= .98 * ma[10].shift()
        pull &= pull_volume <= .5 * volume.shift(n + 1).rolling(10).max()
        flag |= pull & (close > ma[5]) & (close.shift() <= ma[5].shift())
    results["flag"] = flag & up

    pit = pd.Series(False, index=close.index)
    for n in range(3, 8):
        ceiling = hi.shift(n + 1).rolling(30).max()
        floor = lo.shift(n + 1).rolling(30).min()
        low = lo.shift().rolling(n).min()
        setup = (ceiling / floor <= 1.15) & (1 - low / floor).between(.10, .20)
        setup &= volume.shift().rolling(n).mean() <= .8 * volume.shift(n + 1).rolling(30).mean()
        recovered = setup & up & (close >= floor)
        reference = ceiling.where(recovered).ffill(limit=15)
        pit |= (close > reference) & (close.shift() <= reference)
    results["golden_pit"] = pit & up

    ma_frame = pd.DataFrame(ma)
    tight = ma_frame.max(axis=1) / ma_frame.min(axis=1) <= 1.05
    ordered = (ma[5] > ma[10]) & (ma[10] > ma[20]) & (ma[20] > ma[60])
    started = ordered & ~ordered.shift(fill_value=False)
    results["ma_expansion"] = (tight.shift().rolling(20).sum() == 20) & started & up & (close > ma[5])

    # Fixed pivot zones approximate chart geometry without future pivot labels.
    shoulder_l = lo.shift(21).rolling(7).min()
    head = lo.shift(12).rolling(7).min()
    shoulder_r = lo.shift(3).rolling(7).min()
    neck_l = hi.shift(18).rolling(5).max()
    neck_r = hi.shift(9).rolling(5).max()
    neck = pd.concat([neck_l, neck_r], axis=1).max(axis=1)
    shoulders = shoulder_r.between(.95 * shoulder_l, 1.05 * shoulder_l)
    shoulders &= (head <= .95 * shoulder_l) & (head <= .95 * shoulder_r)
    shoulders &= volume.shift(3).rolling(7).mean() >= 1.2 * volume.shift(21).rolling(7).mean()
    results["head_shoulders"] = shoulders & ((neck_l / neck_r - 1).abs() <= .04)
    results["head_shoulders"] &= up & (close > neck) & (close.shift() <= neck)

    bottom_l = lo.shift(15).rolling(10).min()
    bottom_r = lo.shift(2).rolling(9).min()
    double_neck = hi.shift(10).rolling(6).max()
    double = bottom_r.between(.95 * bottom_l, 1.05 * bottom_l)
    double &= (double_neck >= 1.07 * bottom_l) & (double_neck >= 1.07 * bottom_r)
    results["double_bottom"] = double & up & (close > double_neck) & (close.shift() <= double_neck)

    island = pd.Series(False, index=close.index)
    for n in range(2, 11):
        before = lo.shift(n + 1)
        island_high = hi.shift().rolling(n).max()
        island_low = lo.shift().rolling(n).min()
        gap = (before >= 1.003 * island_high) & (lo >= 1.003 * island_high)
        island |= gap & (island_high / island_low <= 1.12)
    results["island"] = island

    # Use raw highs for the existing price-digit exit rule.
    high_cents = np.rint(stock["raw"][:, 1] * 100).astype(int)
    digit = high_cents % 10
    hard_top = (stock["raw"][:, 1] > pd.Series(stock["raw"][:, 1]).shift().rolling(19).max())
    hard_top &= (digit > 0) & (high_cents % 100 == digit * 11)
    # Deduplicate overlapping box lookbacks before applying the common cooldown.
    results["box"] = results.pop("box_20") | results.pop("box_40") | results.pop("box_60")
    return results, hard_top.to_numpy()


def replay(stock, signals, hard_top, calendar):
    buy, filled, _ = entries(stock, signals)
    signals, buy = signals[filled], buy[filled]
    days = stock["day"]
    dates = stock["dates"]
    price = stock["price"][:, 0]
    sell_days = days[hard_top] + 1
    first_top = np.r_[sell_days, len(calendar)][np.searchsorted(sell_days, days[buy] + 1)]
    trades = pd.DataFrame({"symbol": stock["symbol"], "board": stock["board"],
                           "signal": dates[signals], "entry": dates[buy]})
    for n in (5, 10, 20):
        forced = np.minimum(days[buy] + n, first_top)
        sold = exits(stock, forced, len(calendar) - 1)
        trades[f"r{n}"] = np.where(sold >= 0, price[sold] / price[buy] * .9985 / 1.0005 - 1, np.nan)
    return trades


def run(db_path, output, start, end):
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        asof = int(db.execute("SELECT value FROM meta WHERE key='asof_date'").fetchone()[0])
        if end > asof:
            raise ValueError(f"Requested end {end} after snapshot {asof}")
        calendar = market_calendar(db, end)
        rows = db.execute("SELECT symbol,code,name,board,active_status FROM stocks WHERE first_date<=? "
                          "AND (last_date>=? OR last_date IS NULL) ORDER BY symbol", (end, start)).fetchall()
        ledger, counts = [], {}
        for i, row in enumerate(rows, 1):
            stock = load_stock(db, calendar, row, end, v23=True)
            if stock is None:
                continue
            masks, hard_top = setups(stock)
            active = (stock["dates"] >= start) & ~stock["proxy"]
            active &= np.arange(len(active)) >= 120
            active &= pd.Series(stock["amount"]).rolling(20).mean().to_numpy() >= 30_000_000
            # Exclude any overnight adjustment event around a gap; suspensions also break the island.
            if masks["island"].any():
                raw_gap = stock["raw"][1:, 0] / stock["raw"][:-1, 3]
                adj_gap = stock["price"][1:, 0] / stock["price"][:-1, 3]
                clean = np.r_[False, (np.abs(raw_gap / adj_gap - 1) < .002) & (np.diff(stock["day"]) == 1)]
                masks["island"] &= pd.Series(clean).rolling(11).sum().eq(11)
            for key, mask in masks.items():
                candidates = np.flatnonzero(mask & active & ~hard_top)
                selected = []
                for bar in candidates:
                    if not selected or stock["day"][bar] - stock["day"][selected[-1]] >= 20:
                        selected.append(bar)
                if selected:
                    counts[key] = counts.get(key, 0) + len(selected)
                    ledger.append(replay(stock, np.asarray(selected), hard_top, calendar).assign(pattern=key))
            if i % 500 == 0:
                print(f"{i}/{len(rows)}", flush=True)

    trades = pd.concat(ledger, ignore_index=True)
    record = []
    windows = {"full": (start, end), "2015-2020": (start, 20201231),
               "2021-2023": (20210101, 20231231), "bull": (20240924, 20260630),
               "holdout_2024_on": (20240101, end)}
    for name, (first, last) in windows.items():
        for pattern in sorted(masks):
            frame = trades[trades.pattern.eq(pattern) & trades.signal.between(first, last)]
            for n in (5, 10, 20):
                returns = frame[f"r{n}"].dropna()
                record.append({"period": name, "pattern": pattern, "horizon": n, "filled": len(frame),
                               "signals_full": counts.get(pattern, 0), "closed": len(returns),
                               "win_rate": returns.gt(0).mean(), "mean": returns.mean(),
                               "median": returns.median()})
    output.mkdir(parents=True, exist_ok=True)
    trades.to_csv(output / "trades.csv", index=False, encoding="utf-8-sig")
    summary = pd.DataFrame(record)
    summary.to_csv(output / "summary.csv", index=False, encoding="utf-8-sig")
    print(summary.query("period=='full'").to_string(index=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--start", type=int, default=20151203)
    parser.add_argument("--end", type=int, default=20261203)
    args = parser.parse_args()
    run(args.db, args.output, args.start, args.end)
