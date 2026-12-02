"""Compare trend entries and existing TDX screens with fixed capital."""

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

from backtest_v21 import BSE_OPEN, entries, exits, load_stock, market_calendar
from backtest_v22_portfolio import Prices, nav_metrics, simulate


START = 20151201
WINDOWS = {
    "全期": (START, 20261201),
    "早期": (START, 20211231),
    "牛市前": (20220101, 20240923),
    "指定牛市": (20240924, 20260630),
    "牛市后": (20260701, 20261201),
}
ENTRY_NAMES = ("趋势突破", "流动性突破", "量价确认", "相对强势突破")


def available(direct, fallback):
    return np.where(np.isfinite(direct), direct, fallback)


def build_entries(stock, calendar, a2_days, index_strength):
    _, high, low, close = stock["price"].T
    dates, days = stock["dates"], stock["day"]
    volume = pd.Series(stock["volume"])
    close_series = pd.Series(close)
    ma20 = close_series.rolling(20).mean().to_numpy()
    ma60 = close_series.rolling(60).mean().to_numpy()
    previous_high = pd.Series(high).shift(1).rolling(20).max().to_numpy()
    previous_volume = volume.shift(1).rolling(20).mean().to_numpy()
    start = max(START, BSE_OPEN) if stock["board"] == "BSE" else START
    core = ((dates >= start) & (close > ma60) & (ma20 > ma60)
            & (close > previous_high) & (stock["volume"] >= 1.5 * previous_volume))
    core &= available(stock["profit_net"], stock["profit_net_fallback"]) > 0
    core &= available(stock["profit_growth"], stock["profit_fallback"]) > 0
    liquid = (stock["amount"] >= 50_000_000) & ~stock["proxy"]
    recent_a2 = np.searchsorted(a2_days, days, side="right") > np.searchsorted(
        a2_days, days - 19, side="left"
    )
    relative_strength = close_series.pct_change(60).to_numpy() > index_strength[days]
    signal = np.flatnonzero(core)
    if not len(signal):
        return None
    entry, filled, _ = entries(stock, signal)
    entry = np.where(filled, entry, 0)

    # The exit signal uses the closing price, so execution starts the next session.
    fixed = days[entry] + 60
    trend = fixed.copy()
    for index in np.flatnonzero(filled):
        first = entry[index]
        limit = min(len(close), np.searchsorted(days, fixed[index], side="left"))
        failed = np.flatnonzero((close[first:limit] < ma20[first:limit])
                                | (close[first:limit] < low[signal[index]]))
        if len(failed):
            trend[index] = days[first + failed[0]] + 1

    def exit_dates(target):
        positions = exits(stock, target, len(calendar) - 1)
        return np.where(filled & (positions >= 0), dates[positions], np.nan)

    return pd.DataFrame({
        "symbol": stock["symbol"], "signal_date": dates[signal],
        "entry_date": np.where(filled, dates[entry], np.nan),
        "r60_exit": exit_dates(fixed), "trend_exit": exit_dates(trend),
        "signal_amount": stock["amount"][signal],
        "趋势突破": True, "流动性突破": liquid[signal],
        "量价确认": (liquid & recent_a2)[signal],
        "相对强势突破": (liquid & relative_strength)[signal],
    })


def trade_summary(trades):
    closed = trades["return"].dropna()
    gains = closed[closed > 0].sum()
    losses = -closed[closed < 0].sum()
    return {
        "completed": len(closed),
        "win_rate": (closed > 0).mean(),
        "profit_factor": gains / losses if losses > 0 else np.nan,
    }


def coverage(frame, winners, date_field):
    first = frame.groupby("symbol")[date_field].min()
    chosen = winners["symbol"].map(first)
    return {
        "top500_hit": chosen.notna().sum(),
        "top500_early": chosen.lt(winners["first_double"]).sum(),
    }


def run(args):
    fields = ["strategy", "symbol", "signal_date", "entry_date", "entry_state",
              "r60_exit", "sell_def_exit", "signal_amount", "bias_value"]
    source = pd.read_csv(args.v23, usecols=fields)
    a2 = source.loc[source.strategy.eq("量价●主力进场"), ["symbol", "signal_date"]]
    if a2.empty:
        raise ValueError("V2.3 ledger is missing the A2 chart signal")
    old = pd.read_csv(args.v21, usecols=[
        "strategy", "symbol", "signal_date", "entry_date", "entry_state", "r60_exit",
    ])
    old = old[old.strategy.eq("XG3")]
    baseline = source[source.strategy.isin(["XG1", "XG2"])]
    branches = source[source.strategy.isin(["XG1:S_B3", "XG1:S_B1", "XG1:S_WQ"])]
    winners = pd.read_csv(args.winners, usecols=["symbol", "first_double"])
    if len(winners) != 500 or not winners.symbol.is_unique:
        raise ValueError("Expected 500 unique stocks in the bull-market ranking")
    args.output.mkdir(parents=True, exist_ok=True)

    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        end = int(db.execute("SELECT value FROM meta WHERE key='asof_date'").fetchone()[0])
        if end != WINDOWS["全期"][1]:
            raise ValueError("Expected the 2026-12-01 stockdata snapshot")
        cal = market_calendar(db, end)
        index = pd.read_sql_query(
            "SELECT date,close_raw FROM index_daily WHERE symbol='sh000300'", db
        ).set_index("date").close_raw.reindex(cal)
        strength = index.pct_change(60, fill_method=None).to_numpy()
        index_ma120 = index.rolling(120).mean()
        rising_market = index[(index > index_ma120) & (index.rolling(20).mean() > index_ma120)].index
        stocks = db.execute(
            """SELECT symbol,code,name,board,active_status FROM stocks
               WHERE first_date<=? AND (last_date>=? OR last_date IS NULL) ORDER BY symbol""",
            (end, START),
        ).fetchall()
        a2_by_stock = {symbol: np.searchsorted(cal, np.sort(group.signal_date))
                       for symbol, group in a2.groupby("symbol")}
        no_days = np.array([], dtype=int)
        parts = []
        market_amount = []
        old_dates = {symbol: group.signal_date.unique() for symbol, group in old.groupby("symbol")}
        for item in stocks:
            stock = load_stock(db, cal, item, end, v23=True)
            if stock is not None:
                if item[0] in old_dates:
                    match = np.isin(stock["dates"], old_dates[item[0]])
                    market_amount.append(pd.DataFrame({
                        "symbol": item[0], "signal_date": stock["dates"][match],
                        "signal_amount": stock["amount"][match],
                    }))
                part = build_entries(stock, cal, a2_by_stock.get(item[0], no_days), strength)
                if part is not None:
                    parts.append(part)
        old = old.merge(pd.concat(market_amount, ignore_index=True),
                        on=["symbol", "signal_date"], how="left", validate="many_to_one")
        if old.loc[old.entry_state.eq("filled"), "signal_amount"].isna().any():
            raise ValueError("Missing signal-day turnover for an executable XG3 event")
        trend = pd.concat(parts, ignore_index=True)
        if not trend.entry_date.dropna().gt(trend.loc[trend.entry_date.notna(), "signal_date"]).all():
            raise ValueError("Invalid trend entry chronology")
        trend.to_csv(args.output / "trend_signals.csv.gz", index=False, compression="gzip")

        event_rows = []
        event_tables = {"V2.3双核": baseline, "旧版XG3": old}
        event_tables.update({name: trend[trend[name]] for name in ENTRY_NAMES})
        market_gate = trend.signal_date.isin(rising_market)
        gated_breakout = trend[market_gate & trend["流动性突破"]]
        gated_confirmation = trend[market_gate & trend["量价确认"]]
        event_tables.update({"趋势突破·大盘过滤": gated_breakout, "量价确认·大盘过滤": gated_confirmation})
        event_tables.update({name: branches[branches.strategy.eq(key)] for name, key in (
            ("双核内神眼", "XG1:S_B3"), ("双核内启动加速", "XG1:S_B1"),
            ("双核内Alpha006", "XG1:S_WQ"),
        )})
        for name, frame in event_tables.items():
            in_bull = frame[frame.signal_date.between(*WINDOWS["指定牛市"])]
            filled = in_bull[in_bull.entry_date.le(WINDOWS["指定牛市"][1])]
            event_rows.append({
                "strategy": name, "signals": len(in_bull),
                "stocks": in_bull.symbol.nunique(), "fills": len(filled),
                **coverage(filled, winners, "entry_date"),
            })
        event_summary = pd.DataFrame(event_rows)
        if tuple(event_summary.loc[event_summary.strategy.eq("趋势突破"),
                                   ["top500_hit", "top500_early"]].iloc[0]) != (428, 294):
            raise ValueError("Trend baseline disagrees with the verified Top 500 scan")
        event_summary.to_csv(args.output / "event_coverage.csv", index=False)
        print(event_summary.to_string(index=False), flush=True)

        prices = Prices(db, cal, end)
        rows, fills_all = [], []
        specifications = [
            ("V2.3现行", baseline, "sell_def_exit", "deepest"),
            ("V2.3仅换排序", baseline, "sell_def_exit", "high_amount"),
            ("V2.3仅换退出", baseline, "r60_exit", "deepest"),
            ("V2.3统一持有", baseline, "r60_exit", "high_amount"),
            ("旧版XG3", old, "r60_exit", "high_amount"),
            ("趋势突破·大盘过滤·固定60日", gated_breakout, "r60_exit", "high_amount"),
            ("量价确认·大盘过滤·固定60日", gated_confirmation, "r60_exit", "high_amount"),
        ]
        for name in ENTRY_NAMES:
            subset = trend[trend[name]]
            specifications.extend([
                (name + "·固定60日", subset, "r60_exit", "high_amount"),
                (name + "·趋势退出", subset, "trend_exit", "high_amount"),
            ])
        for window, (start, stop) in WINDOWS.items():
            days = cal[(cal >= start) & (cal <= stop)]
            if index.loc[days].isna().any():
                raise ValueError(f"Missing CSI 300 coverage in {window}")
            rows.append({"window": window, "strategy": "沪深300",
                         **nav_metrics(pd.DataFrame({"date": days, "equity": index.loc[days].to_numpy()}))})
            sleeves = {}
            for name, frame, exit_column, rank in specifications:
                eligible = frame[frame.signal_date.between(start, stop) & frame.entry_date.le(stop)]
                candidates = eligible.assign(sell_any_exit=eligible[exit_column].where(eligible[exit_column].le(stop)))
                nav, fills = simulate(prices, days, candidates, 10, rank)
                record = {"window": window, "strategy": name, **nav_metrics(nav), **trade_summary(fills)}
                if window == "指定牛市":
                    record.update(coverage(fills, winners, "entry_date"))
                rows.append(record)
                fills_all.append(fills.assign(window=window, strategy=name))
                if name in {"V2.3现行", "趋势突破·趋势退出", "量价确认·趋势退出",
                            "相对强势突破·趋势退出", "量价确认·大盘过滤·固定60日"}:
                    sleeves[name] = simulate(prices, days, candidates, 5, rank)

            deep_nav, deep_fills = sleeves.pop("V2.3现行")
            for name, (trend_nav, trend_fills) in sleeves.items():
                strategy = "各5仓·" + name
                nav = trend_nav.assign(equity=(deep_nav.equity + trend_nav.equity) / 2)
                fills = pd.concat([deep_fills.assign(sleeve="深坑"), trend_fills.assign(sleeve="趋势")])
                record = {"window": window, "strategy": strategy, **nav_metrics(nav), **trade_summary(fills)}
                if window == "指定牛市":
                    record.update(coverage(fills, winners, "entry_date"))
                rows.append(record)
                fills_all.append(fills.assign(window=window, strategy=strategy))
            print(f"{window}: {len(days)} sessions", flush=True)

    pd.DataFrame(rows).to_csv(args.output / "portfolio_summary.csv", index=False)
    pd.concat(fills_all, ignore_index=True).to_csv(args.output / "portfolio_trades.csv", index=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("db", "v23", "v21", "winners", "output"):
        parser.add_argument(f"--{arg}", required=True, type=Path)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
