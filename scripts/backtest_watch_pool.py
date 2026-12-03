"""Replay watch-pool membership before independent chart entries and exits."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

from backtest_trend_candidates import trade_summary
from backtest_v21 import BSE_OPEN, ROOT, entries, evaluate_batch, load_stock, market_calendar
from backtest_v22_portfolio import Prices, nav_metrics, simulate
from backtest_v23_portfolio import PRICE_TOPS, price_top_exit_dates


def latest_prior_pool_day(session_indices, pool_indices):
    """Return the most recent strictly earlier pool session, or -1."""
    padded = np.r_[-1, pool_indices]
    return padded[np.searchsorted(pool_indices, session_indices, side="left")]


def candidate_orders(stock, calendar, signals, pool, chart_sells, tops, bias):
    days, dates = stock["day"], stock["dates"]
    buy, filled, _ = entries(stock, signals)
    signals, buy = signals[filled], buy[filled]
    prior = latest_prior_pool_day(days[signals], days[pool])
    buy_dates = dates[buy]
    chart_exit = price_top_exit_dates(stock, calendar, buy_dates, dates[chart_sells])
    hard_exit = price_top_exit_dates(stock, calendar, buy_dates, dates[tops])
    exit_dates = np.fmin(chart_exit, hard_exit)
    return pd.DataFrame({
        "symbol": stock["symbol"], "signal_date": dates[signals], "entry_date": buy_dates,
        "pool_date": np.where(prior >= 0, calendar[np.maximum(prior, 0)], np.nan),
        "pool_age": np.where(prior >= 0, days[signals] - prior, np.inf),
        "bias_value": bias[signals], "sell_any_exit": exit_dates,
        "block_reentry_on_exit": hard_exit == exit_dates,
    })


def run(args):
    meta = json.loads((args.events.parent / "run.json").read_text(encoding="utf-8"))
    start, end = meta["start"], meta["end"]
    if meta["formula_version"] != "2.3":
        raise ValueError("Expected original V2.3 event ledger")
    source = pd.read_csv(args.events, usecols=["symbol", "strategy", "signal_date"])
    references = ("XG1:S_B3", "XG2", *PRICE_TOPS)
    expected = {key: {symbol: np.sort(group.signal_date.to_numpy())
                      for symbol, group in source[source.strategy.eq(key)].groupby("symbol")}
                for key in references}
    counts = dict.fromkeys(references, 0)
    paths = sorted((ROOT / "formulas").glob("0[1245]_*.txt"))
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        if end != int(db.execute("SELECT value FROM meta WHERE key='asof_date'").fetchone()[0]):
            raise ValueError("Stockdata and ledger end dates differ")
        calendar = market_calendar(db, end)
        identities = db.execute(
            "SELECT symbol,code,name,board,active_status FROM stocks WHERE first_date<=? "
            "AND (last_date>=? OR last_date IS NULL) ORDER BY symbol", (end, start),
        ).fetchall()
        parts, symbols, bars = [], 0, 0
        allowed_boards = {"SH_MAIN", "SZ_MAIN", "CHINEXT"}
        boards = {row[0]: row[3] for row in identities}
        for offset in range(0, len(identities), 96):
            batch = [load_stock(db, calendar, identity, end, v23=True)
                     for identity in identities[offset:offset + 96]]
            batch = [stock for stock in batch if stock is not None]
            if not batch:
                continue
            result = evaluate_batch(batch, paths, v23=True)
            for col, stock in enumerate(batch):
                symbol, dates = stock["symbol"], stock["dates"]
                active = dates >= (max(start, BSE_OPEN) if stock["board"] == "BSE" else start)
                if not active.any():
                    continue
                symbols += 1
                bars += int(active.sum())
                row = {key: arr[:len(dates), col] > 0 for key, arr in result.items()}
                for name, reference in zip(("XG1", "XG2", *PRICE_TOPS), references):
                    found = dates[row[name] & active]
                    np.testing.assert_array_equal(found, expected[reference].get(symbol, []), err_msg=f"{symbol} {name}")
                    counts[reference] += len(found)
                pool = (row["XG1"] | row["XG2"]) & active
                if not pool.any():
                    continue
                chart_sells = active & (row["SELL_HOT"] | row["SELL_DIV"] | row["SELL_BRK"] | row["SELL_DEF"])
                tops = active & (row[PRICE_TOPS[0]] | row[PRICE_TOPS[1]])
                buy_signal = active & row["TECHBUY"] & ~tops
                parts.append(candidate_orders(stock, calendar, np.flatnonzero(buy_signal), pool,
                                              chart_sells, tops, result["bias"][:len(dates), col]))
            if offset % 960 == 0:
                print(f"Scanned {symbols}/{len(identities)} stocks", flush=True)

        if (symbols, bars) != (meta["symbols"], meta["bars"]):
            raise ValueError("Database coverage differs from the reference ledger")
        if any(counts[key] != sum(map(len, expected[key].values())) for key in references):
            raise ValueError("Missing reference signals")
        candidates = pd.concat(parts, ignore_index=True)
        prices = Prices(db, calendar, end)
        summary, trades, cash_curves, rejected = [], [], [], []
        windows = {"全期": (start, end), "2015–2020": (start, 20201231), "2021–2023": (20210101, 20231231),
                   "2024至今": (20240101, end), "指定牛市": (20240924, 20260630), "牛市后": (20260701, end)}
        for window, (first, last) in windows.items():
            days = calendar[(calendar >= first) & (calendar <= last)]
            cases = ((20, 5),) if args.paper_cash is not None else ((10, 10), (20, 10), (40, 10))
            for lookback, slots in cases:
                orders = candidates[candidates.pool_date.ge(first) & candidates.entry_date.le(last)
                                    & candidates.pool_age.le(lookback)]
                skipped = []
                if args.paper_cash is not None:
                    orders = orders[orders.symbol.map(boards).isin(allowed_boards)]
                nav, fills = simulate(prices, days, orders, slots, "deepest", paper_cash=args.paper_cash,
                                      rejections=skipped)
                if not fills.empty:
                    fields = ["symbol", "signal_date", "entry_date"]
                    fills = fills.merge(orders[fields + ["pool_date"]], on=fields, validate="one_to_one")
                key = {"window": window, "pool_sessions": lookback, "slots": slots}
                record = {**key, **nav_metrics(nav), **trade_summary(fills), "eligible_entries": len(orders),
                          "avg_utilization": nav.utilization.mean(), "open_positions": nav.positions.iloc[-1]}
                if args.paper_cash is not None:
                    fills["board"] = fills.symbol.map(boards)
                    if not fills.board.isin(allowed_boards).all():
                        raise ValueError("A fill falls outside account permissions")
                    record.update(initial_cash=args.paper_cash, final_equity=nav.equity.iloc[-1], lot_skips=len(skipped), flat_sessions=int(nav.positions.eq(0).sum()))
                    cash_curves.append(nav.assign(**key))
                    rejected.append(pd.DataFrame(skipped, columns=["symbol", "entry_date", "budget", "raw_open"]).assign(**key))
                summary.append(record)
                trades.append(fills.assign(**key))

    args.output.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(summary).to_csv(args.output / "portfolio_summary.csv", index=False, encoding="utf-8-sig")
    pd.concat(trades, ignore_index=True).to_csv(args.output / "trades.csv", index=False, encoding="utf-8-sig")
    if args.paper_cash is not None:
        pd.concat(cash_curves, ignore_index=True).to_csv(args.output / "daily_equity.csv", index=False, encoding="utf-8-sig")
        pd.concat(rejected, ignore_index=True).to_csv(args.output / "lot_skips.csv", index=False, encoding="utf-8-sig")
    (args.output / "run.json").write_text(json.dumps({"start": start, "end": end, "symbols": symbols, "bars": bars,
                                                       "verified_signals": counts}, ensure_ascii=False), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("db", "events", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--paper-cash", type=int, help="Initial cash for the main-board and ChiNext whole-lot simulation")
    args = parser.parse_args()
    if args.paper_cash is not None and args.paper_cash <= 0:
        parser.error("--paper-cash must be positive")
    run(args)


if __name__ == "__main__":
    main()
