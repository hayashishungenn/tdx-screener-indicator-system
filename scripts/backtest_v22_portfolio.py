"""Fixed-capital V2.2 portfolio simulation using the point-in-time event ledger."""

import argparse
from dataclasses import dataclass
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

from backtest_v21 import load_stock, market_calendar


INITIAL_CASH = 1_000_000
BUY_FEE, SELL_FEE = 0.0005, 0.0015
STRATEGIES = {
    "XG1_base": ("XG1:base",),
    "XG1_v22": ("XG1",),
    "XG1_breadth": ("XG1:base",),
    "XG1_v22_breadth": ("XG1",),
    "XG2_base": ("XG2:base",),
    "XG2_depth": ("XG2:depth",),
    "XG2_finance": ("XG2:finance",),
    "XG2_v22": ("XG2",),
    "dual_base": ("XG1:base", "XG2:base"),
    "dual_v22": ("XG1", "XG2"),
}


@dataclass
class Position:
    symbol: str
    signal_date: int
    entry_date: int
    exit_date: int | None
    units: float
    cost: float
    block_reentry_on_exit: bool = False


class Prices:
    def __init__(self, db, calendar, end):
        self.db = db
        self.calendar = calendar
        self.end = end
        self.cache = {}

    def at(self, symbol, date, *, opening, exact=False):
        if symbol not in self.cache:
            identity = self.db.execute(
                "SELECT symbol,code,name,board,active_status FROM stocks WHERE symbol=?", (symbol,)
            ).fetchone()
            stock = load_stock(self.db, self.calendar, identity, self.end)
            self.cache[symbol] = stock["dates"], stock["price"]
        dates, adjusted = self.cache[symbol]
        i = dates.searchsorted(date, side="right") - 1
        if i < 0 or (exact and dates[i] != date):
            raise ValueError(f"Missing execution bar: {symbol} {date}")
        return float(adjusted[i, 0 if opening and dates[i] == date else 3])

    def raw_open(self, symbol, date):
        row = self.db.execute("SELECT open_raw FROM daily_prices WHERE symbol=? AND date=?", (symbol, int(date))).fetchone()
        if row is None or row[0] <= 0:
            raise ValueError(f"Missing raw execution price: {symbol} {date}")
        return row[0] / 100


def paper_fee(gross, date, selling):
    stamp = (0.001 if date < 20230828 else 0.0005) if selling else 0
    return max(5.0, gross * BUY_FEE) + gross * stamp


def paper_shares(budget, raw_open):
    gross_budget = max(0.0, min(budget - 5.0, budget / (1 + BUY_FEE)))
    return int(gross_budget / (100 * raw_open)) * 100


def simulate(prices, dates, candidates, slots, order, *, paper_cash=None, rejections=None):
    cash = INITIAL_CASH if paper_cash is None else paper_cash
    holdings = {}
    marks, completed = [], []
    prev_date = None
    if order == "moderate":
        candidates = candidates.assign(bias_distance=(candidates["bias_value"] + 20).abs())
    keys, ascending = {
        "deepest": (["bias_value", "symbol"], [True, True]),
        "code_order": (["symbol"], [True]),
        "moderate": (["bias_distance", "symbol"], [True, True]),
        "high_amount": (["signal_amount", "symbol"], [False, True]),
    }[order]
    ranked = candidates.sort_values(keys, ascending=ascending, kind="stable").drop_duplicates(
        ["entry_date", "symbol"]
    )
    arrivals = {int(date): list(g.itertuples(index=False))
                for date, g in ranked.groupby("entry_date", sort=False)}

    for date in dates:
        if prev_date is not None:
            departing = [pos for pos in holdings.values() if pos.exit_date == date]
            blocked_reentries = {pos.symbol for pos in departing if pos.block_reentry_on_exit}
            for pos in departing:
                gross = pos.units * prices.at(pos.symbol, date, opening=True, exact=True)
                net = gross * (1 - SELL_FEE) if paper_cash is None else max(0, gross - paper_fee(gross, date, True))
                cash += net
                completed.append({
                    "symbol": pos.symbol, "signal_date": pos.signal_date, "entry_date": pos.entry_date,
                    "exit_date": date, "cost": pos.cost, "net_proceeds": net,
                    "return": net / pos.cost - 1,
                })
                del holdings[pos.symbol]

            open_equity = cash + sum(pos.units * prices.at(pos.symbol, date, opening=True)
                                     for pos in holdings.values())
            target = open_equity / slots
            for candidate in arrivals.get(date, ()):
                if len(holdings) >= slots or cash < 0.01:
                    break
                if candidate.symbol in holdings or candidate.symbol in blocked_reentries:
                    continue
                if candidate.signal_date != prev_date:
                    raise ValueError("Portfolio candidate did not arrive on the next session")
                if pd.notna(candidate.sell_any_exit) and candidate.sell_any_exit <= date:
                    raise ValueError("Portfolio order would sell on or before its entry date")
                budget = min(cash, target)
                entry_open = prices.at(candidate.symbol, date, opening=True, exact=True)
                cost = budget
                units = cost / ((1 + BUY_FEE) * entry_open)
                if paper_cash is not None:
                    raw_open = prices.raw_open(candidate.symbol, date)
                    shares = paper_shares(budget, raw_open)
                    if not shares:
                        if rejections is not None:
                            rejections.append((candidate.symbol, int(date), budget, raw_open))
                        continue
                    gross = shares * raw_open
                    cost = gross + paper_fee(gross, date, False)
                    units = gross / entry_open
                holdings[candidate.symbol] = Position(
                    candidate.symbol, prev_date, date,
                    int(candidate.sell_any_exit) if pd.notna(candidate.sell_any_exit) else None,
                    units, cost,
                    getattr(candidate, "block_reentry_on_exit", False),
                )
                cash -= cost

        position_value = sum(pos.units * prices.at(pos.symbol, date, opening=False)
                             for pos in holdings.values())
        equity = cash + position_value
        if cash < -1e-8 or len(holdings) > slots or equity <= 0:
            raise ValueError("Portfolio is outside its cash or capacity limit")
        marks.append((date, equity, cash, len(holdings), position_value / equity))
        prev_date = date
    for pos in holdings.values():
        mark = pos.units * prices.at(pos.symbol, dates[-1], opening=False)
        completed.append({"symbol": pos.symbol, "signal_date": pos.signal_date,
                          "entry_date": pos.entry_date, "exit_date": None, "cost": pos.cost,
                          "net_proceeds": None, "return": None, "ending_mark": mark})
    nav = pd.DataFrame(marks, columns=("date", "equity", "cash", "positions", "utilization"))
    fills = pd.DataFrame(completed, columns=("symbol", "signal_date", "entry_date", "exit_date", "cost",
                                               "net_proceeds", "return", "ending_mark"))
    return nav, fills


def nav_metrics(nav):
    equity = nav["equity"]
    net = equity.iloc[-1] / equity.iloc[0] - 1
    dates = pd.to_datetime(nav["date"].astype(str), format="%Y%m%d")
    years = (dates.iloc[-1] - dates.iloc[0]).days / 365.2425
    daily = equity.pct_change().dropna()
    return {
        "total_return": net, "cagr": (1 + net) ** (1 / years) - 1,
        "max_drawdown": (equity / equity.cummax() - 1).min(),
        "sharpe_0": daily.mean() / daily.std() * np.sqrt(252) if daily.std() > 0 else np.nan,
    }


def run(args):
    columns = ["strategy", "symbol", "signal_date", "entry_date", "entry_state",
               "sell_any_exit", "bias_value"]
    allowed = {item for entries in STRATEGIES.values() for item in entries}
    chunks = pd.read_csv(args.events, usecols=columns, chunksize=100_000)
    ledger = pd.concat((chunk[chunk["strategy"].isin(allowed)] for chunk in chunks), ignore_index=True)
    breadth = ledger[ledger["strategy"].eq("XG1:base")].groupby("signal_date").size()
    broad_days = breadth.index[breadth >= 10]
    orders = ledger[ledger["entry_state"].eq("filled")].copy()
    with sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True) as db:
        calendar = market_calendar(db, args.end)
        prices = Prices(db, calendar, args.end)
        index = pd.read_sql_query(
            "SELECT date, close_raw FROM index_daily WHERE symbol='sh000300' AND date BETWEEN ? AND ?",
            db, params=(args.start, args.end),
        ).set_index("date")["close_raw"]
        tables, all_nav, all_fills = [], [], []
        for window, start in (("full", args.start), ("last12_cold", args.recent_start)):
            dates = calendar[calendar >= start]
            market = index.loc[dates]
            benchmark_nav = pd.DataFrame({
                "date": dates, "equity": market.to_numpy() / market.iloc[0] * INITIAL_CASH,
            })
            benchmark_key = {"strategy": "CSI300_price", "window": window}
            tables.append({**benchmark_key, **nav_metrics(benchmark_nav)})
            all_nav.append(benchmark_nav.assign(**benchmark_key))
            for strategy, sources in STRATEGIES.items():
                chosen = orders[orders["strategy"].isin(sources) & (orders["signal_date"] >= start)]
                if strategy.endswith("_breadth"):
                    chosen = chosen[chosen["signal_date"].isin(broad_days)]
                policies = [(5, "deepest")]
                if strategy in ("dual_base", "dual_v22"):
                    policies.extend(((10, "deepest"), (5, "code_order")))
                for slots, order in policies:
                    nav, fills = simulate(prices, dates, chosen, slots, order)
                    sale = fills["return"].dropna()
                    common = {"strategy": strategy, "window": window, "slots": slots, "rank": order}
                    tables.append({**common, **nav_metrics(nav), "completed": len(sale),
                                   "open_positions": int(nav["positions"].iloc[-1]),
                                   "trade_win_rate": (sale > 0).mean(),
                                   "avg_utilization": nav["utilization"].mean()})
                    all_nav.append(nav.assign(**common))
                    all_fills.append(fills.assign(**common))
    args.output.mkdir(parents=True, exist_ok=True)
    for name, frame in (
        ("portfolio_summary.csv", pd.DataFrame(tables)),
        ("portfolio_nav.csv", pd.concat(all_nav, ignore_index=True)),
        ("portfolio_trades.csv", pd.concat(all_fills, ignore_index=True)),
    ):
        frame.to_csv(args.output / name, index=False, encoding="utf-8-sig", float_format="%.10g")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--start", type=int, default=20151201)
    parser.add_argument("--end", type=int, default=20261201)
    parser.add_argument("--recent-start", type=int, default=20251201)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
