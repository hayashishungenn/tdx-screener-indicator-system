"""Compare independently rewritten confirmation rules on existing signal ledgers."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

from backtest_seven_setups import replay
from backtest_v21 import load_stock, market_calendar
from backtest_w_pivots import hard_tops


def run(root, db_path, output, indicators):
    shapes_path = root / "策略研究/七种技术形态十一年回测_20261204"
    shape = pd.read_csv(shapes_path / "trades.csv").rename(columns={"pattern": "family"})
    w = pd.read_csv(shapes_path / "W底拐点优化/trades.csv", usecols=["symbol", "signal", "case"]).query("case=='pivots_with_gap'")
    w["family"] = "w_pivots"
    core = pd.read_csv(root / "V2.3十一年回测_20261202/events.csv.gz",
                       usecols=["strategy", "symbol", "signal_date", "entry_state", "entry_date", "r20"])
    indicator_names = ["主图★启动[选]", "主图▲修复", "深坑★启动", "深坑★极底",
                       "量价●主力进场", "量价★双轨共振"]
    names = indicator_names if indicators else ["XG1", "XG2"]
    core = core[core.strategy.isin(names) & core.entry_state.eq("filled")]
    core = core.rename(columns={"strategy": "family", "signal_date": "signal", "entry_date": "entry"})
    weekly = pd.read_csv(root / "策略研究/每周观察池/out/评分观察池_十一年回测/weekly_pool.csv")
    weekly = weekly.rename(columns={"date": "signal", "r20": "pool_mark"})
    weekly = weekly[weekly.pool_mark.notna()].assign(family="百亿评分池")
    ledger = core if indicators else pd.concat([shape, w, core, weekly], ignore_index=True)
    start, end = 20151203, 20261203
    results = []
    with closing(sqlite3.connect(db_path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        calendar = market_calendar(db, end)
        rows = {x[0]: x for x in db.execute("select symbol,code,name,board,active_status from stocks")}
        for count, (symbol, group) in enumerate(ledger.groupby("symbol"), 1):
            stock = load_stock(db, calendar, rows[symbol], end, v23=True)
            dates = stock["dates"]
            indexes = np.searchsorted(dates, group.signal.to_numpy())
            np.testing.assert_array_equal(dates[indexes], group.signal.to_numpy())
            close = pd.Series(stock["price"][:, 3])
            high = pd.Series(stock["price"][:, 1])
            volume = pd.Series(stock["volume"])
            ma20, ma30, ma60 = (close.rolling(n).mean() for n in (20, 30, 60))
            vol_ratio = volume / volume.rolling(10).mean().shift()
            filters = {
                "站回20日线": (close >= ma20) & (ma20 >= ma20.shift(3)),
                "30日均线向上": ma30 >= ma30.shift(5),
                "60日趋势向上": (close > ma60) & (ma60 > ma60.shift(10)),
                "量价确认": (close > high.rolling(5).max().shift()) & (vol_ratio >= 1.5),
            }
            signals = np.unique(indexes)
            tops = hard_tops(stock)
            common = replay(stock, signals[~tops[signals]], tops, calendar).set_index("signal")
            evaluated = group[["symbol", "signal", "family"]].copy()
            evaluated["net20"] = evaluated.signal.map(common.r20)
            for name, mask in filters.items():
                evaluated[name] = mask.to_numpy()[indexes]
            results.append(evaluated)
            if count % 1000 == 0:
                print(count, flush=True)
    data = pd.concat(results, ignore_index=True).drop_duplicates(["symbol", "signal", "family"])
    ranges = {"2015–2020": (start, 20201231), "2021–2023": (20210101, 20231231),
              "2024后": (20240101, end), "指定牛市": (20240924, 20260630), "全期": (start, end)}
    metrics = []
    for family, group in data.groupby("family"):
        for period, (first, last) in ranges.items():
            subset = group[group.signal.between(first, last) & group.net20.notna()]
            for candidate in ["原信号", *filters]:
                net = subset.net20 if candidate == "原信号" else subset.loc[subset[candidate], "net20"]
                metrics.append({"原策略或形态": family, "阶段": period, "条件": candidate,
                                "笔数": len(net), "原笔数": len(subset), "胜率": net.gt(0).mean(),
                                "平均净收益": net.mean(), "中位净收益": net.median()})
    result = pd.DataFrame(metrics)
    assert result.groupby(["原策略或形态", "阶段"]).size().eq(5).all()
    assert result["笔数"].le(result["原笔数"]).all()
    output.mkdir(parents=True, exist_ok=True)
    result.to_csv(output / "规则对照.csv", index=False, encoding="utf-8-sig")
    data.to_csv(output / "逐信号结果.csv", index=False, encoding="utf-8-sig")
    print("families", sorted(data.family.unique()), "signals", len(data), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "db", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--indicators", action="store_true")
    args = parser.parse_args()
    run(args.root, args.db, args.output, args.indicators)
