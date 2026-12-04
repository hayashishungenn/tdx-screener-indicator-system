"""Describe price phases, weekly trend and daily setups for the original top 500."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

from backtest_seven_setups import setups
from backtest_v21 import load_stock, market_calendar
from export_seven_setups_by_stock import PATTERNS

START = 20221130
BULL = 20240924
BULL_END = 20260630
PERIODS = {"蓄势期": (START, BULL - 1), "牛市期": (BULL, BULL_END),
           "牛市后": (BULL_END + 1, 99999999), "全期": (START, 99999999)}


def phase(stock, first, last):
    dates = stock["dates"]
    close = stock["price"][:, 3]
    indexes = np.flatnonzero((dates >= first) & (dates <= last))
    if not len(indexes):
        return {}
    i, j = indexes[0], indexes[-1]
    base = i if first == START else max(i - 1, 0)
    prices = close[base:j + 1]
    low, high = indexes[np.argmin(close[indexes])], indexes[np.argmax(close[indexes])]
    drawdowns = prices / np.maximum.accumulate(prices) - 1
    trough = int(np.argmin(drawdowns))
    peak = int(np.argmax(prices[:trough + 1]))
    return {"首日": dates[i], "末日": dates[j], "基准日": dates[base], "交易日": len(indexes),
            "复权涨幅": close[j] / close[base] - 1, "最大回撤": drawdowns[trough],
            "回撤起点": dates[base + peak], "回撤低点": dates[base + trough],
            "最低收盘日": dates[low], "最高收盘日": dates[high],
            "低点至期末": close[j] / close[low] - 1, "期末距阶段高": close[j] / close[high] - 1}


def trend(stock, complete_weeks):
    dates = stock["dates"]
    close = stock["price"][:, 3]
    days = pd.to_datetime(dates.astype(str))
    daily = pd.Series(close, index=days)
    weekly = daily.groupby(days.to_period("W-FRI")).last().reindex(complete_weeks)
    weekly = weekly.loc[:days[-1].to_period("W-FRI")]
    if weekly.empty or weekly.dropna().empty:
        return {"周线结构": "历史不足"}
    weekly = weekly.dropna()
    latest = weekly.iloc[-1]
    w10 = weekly.rolling(10).mean()
    w30 = weekly.rolling(30).mean()
    w60 = weekly.rolling(60).mean()
    fast, slow = w10.iloc[-1], w30.iloc[-1]
    slope = w30.pct_change(4, fill_method=None).iloc[-1]
    if not np.isfinite(slope):
        label = "历史不足"
    elif latest > fast > slow and slope > 0:
        label = "多头上行"
    elif latest < fast < slow and slope < 0:
        label = "空头下行"
    elif latest < fast and latest >= slow and slope > 0:
        label = "上涨趋势回撤"
    elif latest > fast and latest < slow and slope < 0:
        label = "下行趋势反弹"
    else:
        label = "震荡或转换"
    result = {"周线结构": label, "周线截至": str(weekly.index[-1].end_time.date()),
              "距10周线": latest / fast - 1, "距30周线": latest / slow - 1,
              "距60周线": latest / w60.iloc[-1] - 1, "30周均线四周变化": slope}
    for n in (5, 10, 20, 60, 250):
        result[f"距日MA{n}"] = close[-1] / daily.rolling(n).mean().iloc[-1] - 1
    return result


def run(db_path, ranking, output):
    ranks = pd.read_csv(ranking).loc[:, ["rank", "symbol", "name", "board", "bull_return", "first_double"]]
    if len(ranks) != 500 or ranks.symbol.nunique() != 500:
        raise ValueError("Expected 500 original ranking members")
    rows, events, phases = [], [], []
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        end = int(db.execute("SELECT value FROM meta WHERE key='asof_date'").fetchone()[0])
        calendar = market_calendar(db, end)
        calendar_dates = pd.to_datetime(calendar.astype(str))
        weeks = calendar_dates.to_period("W-FRI").unique()
        if calendar_dates[-1].day_of_week < 4:
            weeks = weeks[:-1]
        for row in ranks.to_dict("records"):
            symbol = row["symbol"]
            identity = db.execute("SELECT symbol,code,name,board,active_status FROM stocks WHERE symbol=?",
                                  (symbol,)).fetchone()
            stock = load_stock(db, calendar, identity, end, v23=True)
            dates = stock["dates"]
            current = {"区间实际首日": dates[dates >= START][0], "行情最后日": dates[-1],
                       "数据未到截止日": dates[-1] < end, **trend(stock, weeks)}
            masks, hard_top = setups(stock)
            raw_gap = stock["raw"][1:, 0] / stock["raw"][:-1, 3]
            adj_gap = stock["price"][1:, 0] / stock["price"][:-1, 3]
            valid_gap = np.r_[False, (np.abs(raw_gap / adj_gap - 1) < .002) & (np.diff(stock["day"]) == 1)]
            masks["island"] &= pd.Series(valid_gap).rolling(11).sum().eq(11)
            active = (dates >= START) & (np.arange(len(dates)) >= 120)
            for key, mask in {**masks, "hard_top": hard_top}.items():
                selected = []
                for i in np.flatnonzero(np.asarray(mask) & active):
                    if key == "hard_top" or not selected or stock["day"][i] - stock["day"][selected[-1]] >= 20:
                        selected.append(i)
                name = PATTERNS.get(key, "对子顶或豹子顶")
                current[name+"次数"] = len(selected)
                current[name+"首次"] = int(dates[selected[0]]) if selected else None
                current[name+"最近"] = int(dates[selected[-1]]) if selected else None
                for i in selected:
                    bucket = "蓄势期" if dates[i] < BULL else "牛市期" if dates[i] <= BULL_END else "牛市后"
                    events.append({"rank": row["rank"], "symbol": symbol, "name": row["name"],
                                   "date": dates[i], "period": bucket, "shape": name})
            for label, (first, last) in PERIODS.items():
                metrics = phase(stock, first, last)
                phases.append({**row, "阶段": label, **metrics})
                current.update({label + key: value for key, value in metrics.items()})
            rows.append({**row, **current})
    summary = pd.DataFrame(rows)
    phase_table = pd.DataFrame(phases)
    event_table = pd.DataFrame(events)
    assert len(summary) == 500 and len(phase_table) == 2000
    assert event_table.date.between(START, end).all()
    output.mkdir(parents=True, exist_ok=True)
    for frame, name in ((summary, "500只逐股走势与形态"), (phase_table, "500只分阶段走势"),
                        (event_table, "技术形态逐日记录")):
        frame.to_csv(output / f"{name}.csv", index=False, encoding="utf-8-sig")
    print(f"end={end}, covered={len(summary)}, late={summary['区间实际首日'].gt(START).sum()}, "
          f"stale={summary['数据未到截止日'].sum()}, events={len(event_table)}")
    print(summary["周线结构"].value_counts().to_string())
    for label, frame in phase_table.groupby("阶段", sort=False):
        values = frame["复权涨幅"].dropna()
        print(label, len(values), "positive", values.gt(0).sum(), "median", round(values.median(), 5),
              "median_drawdown", round(frame["最大回撤"].median(), 5))
    print(event_table[event_table["shape"].ne("对子顶或豹子顶")].pivot_table(
        index="shape", columns="period", values="symbol", aggfunc="nunique", fill_value=0).to_string())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("db", "ranking", "output"):
        parser.add_argument("--" + option, required=True, type=Path)
    args = parser.parse_args()
    run(args.db, args.ranking, args.output)
