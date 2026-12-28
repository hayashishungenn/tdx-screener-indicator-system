"""财务风险标记和周池回测。Python 3.12 + pandas + numpy。"""
from pathlib import Path
import argparse
import math
import sqlite3

import pandas as pd
import numpy as np

from pit import known_financial_date, parse_f314_date


def _to_float_or_nan(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return float("nan")
    return number if math.isfinite(number) else float("nan")


def _report_records(fin):
    fields = ("report_date", "avail_date", "f314", "f074", "f096", "f107")
    frame = fin.copy()
    for name in fields:
        if name not in frame.columns:
            frame[name] = np.nan
    ann = [parse_f314_date(v, r) for v, r in zip(frame["f314"], frame["report_date"])]
    known = [known_financial_date(a, b) for a, b in zip(frame["avail_date"], ann)]
    frame = frame.assign(ann=ann, known=known)
    frame = frame[frame["known"].notna()].copy()
    records = {}
    for row in frame.to_dict("records"):
        symbol = str(row["symbol"])
        item = {
            "symbol": symbol,
            "report_date": int(round(_to_float_or_nan(row["report_date"]))),
            "avail_date": int(round(_to_float_or_nan(row["avail_date"]))),
            "f314": _to_float_or_nan(row["f314"]),
            "f074": _to_float_or_nan(row["f074"]),
            "f096": _to_float_or_nan(row["f096"]),
            "f107": _to_float_or_nan(row["f107"]),
            "ann": row.get("ann"),
            "known": int(row["known"]),
        }
        records.setdefault(symbol, []).append(item)
    for symbol, items in records.items():
        items.sort(key=lambda x: (x["known"], x["report_date"]))
    return records


def flag(events, fin):
    """按 PIT 可见性标记财务风险。

    对每个 ``(symbol, date)``，先在所有 ``known = max(avail_date, f314)``
    严格早于 ``date`` 的已披露报告中，按 ``report_date`` 选择最新一期；
    再匹配其去年同期报告（同样要求 ``known_y < date``）。这避免了
    ``merge_asof(..., right_on='avail_date')`` 在 0430 年报/一季报同日
    ``avail_date`` 冲突时丢弃已披露年报的问题。
    """
    events = events.reset_index(drop=True).copy()
    records = _report_records(fin)
    event_columns = list(events.columns)
    report_fields = ("report_date", "avail_date", "f314", "f074", "f096", "f107", "known")
    rows = []
    if events.empty:
        out = events.copy()
        for name in report_fields:
            out[name] = np.nan
            out[name + "_y"] = np.nan
        for name in ("valid", "sales", "profit", "cash"):
            out[name] = pd.Series(dtype=bool)
        out["count"] = pd.Series(dtype=int)
        out["risk"] = pd.Series(dtype=int)
        return out
    for symbol, group in events.groupby("symbol", sort=False, dropna=False):
        symbol_key = str(symbol)
        reports = records.get(symbol_key, [])
        prior_map = {}
        for report in reports:
            prior_map[report["report_date"]] = report
        ordered = group.assign(_order=group.index).sort_values(["date", "_order"])
        pointer = 0
        best = None
        for row in ordered.to_dict("records"):
            date_value = int(round(_to_float_or_nan(row["date"])))
            while pointer < len(reports) and reports[pointer]["known"] < date_value:
                candidate = reports[pointer]
                pointer += 1
                if best is None or (
                    candidate["report_date"], candidate["known"]
                ) >= (best["report_date"], best["known"]):
                    best = candidate
            out = {name: row.get(name) for name in event_columns}
            out["_order"] = int(row["_order"])
            if best is None:
                for name in report_fields:
                    out[name] = np.nan
                for name in ("report_date", "avail_date", "f314", "f074", "f096", "f107", "known"):
                    out[name + "_y"] = np.nan
                out.update(valid=False, sales=False, profit=False, cash=False, count=0, risk=0)
                rows.append(out)
                continue
            prior = prior_map.get(best["report_date"] - 10000)
            for name in report_fields:
                out[name] = best[name]
            if prior is None:
                for name in report_fields:
                    out[name + "_y"] = np.nan
                known_y = float("nan")
                f074_y = f096_y = f107_y = float("nan")
            else:
                for name in report_fields:
                    out[name + "_y"] = prior[name]
                known_y = float(prior["known"])
                f074_y, f096_y, f107_y = prior["f074"], prior["f096"], prior["f107"]
            out["known_y"] = known_y
            f074, f096, f107 = best["f074"], best["f096"], best["f107"]
            ok = bool(
                math.isfinite(known_y)
                and known_y < date_value
                and math.isfinite(f074_y)
                and f074_y > 0
                and math.isfinite(f074)
                and f074 >= 0
                and all(math.isfinite(x) for x in (f096, f096_y, f107, f107_y))
            )
            sales = bool(ok and f074 <= 0.9 * f074_y)
            profit = bool(ok and (f096 < 0 or (f096_y > 0 and f096 <= 0.7 * f096_y)))
            cash = bool(ok and f107 < 0 and f107 < f107_y)
            count = int(sales) + int(profit) + int(cash)
            out.update(valid=ok, sales=sales, profit=profit, cash=cash,
                       count=count, risk=int(count >= 2))
            rows.append(out)
    z = pd.DataFrame(rows).sort_values("_order").drop(columns="_order").reset_index(drop=True)
    assert not z.duplicated(["date", "symbol"]).any()
    ok_rows = z[z["valid"].astype(bool)]
    assert ((ok_rows["known"] < ok_rows["date"]) & (ok_rows["known_y"] < ok_rows["date"])).all()
    return z


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--db',required=True)
    p.add_argument('--events',default='../放开旧过滤明细.csv')
    p.add_argument('--features',default='../features.csv.gz')
    a=p.parse_args()
    db=sqlite3.connect(Path(a.db).resolve().as_uri()+'?mode=ro',uri=True)
    db.execute('PRAGMA query_only=ON')
    fin=pd.read_sql('select symbol, report_date, avail_date, f314, f074, f096, f107 from financials where report_date>=20160101 and avail_date>0',db)
    db.close()
    events=pd.read_csv(a.events)
    z=flag(events,fin)
    feat=pd.read_csv(a.features,usecols=['date','symbol','r5','r20','exit5','exit20'])
    z=z.merge(feat,on=['date','symbol'],validate='1:1')
    assert len(z)==len(events)
    rows=[]
    for stage,lo,hi in [('开发',20180101,20240101),('验证',20240101,20250101),('留出',20250101,20261212)]:
        x=z[(z.date>=lo)&z.exit20.between(lo,hi-1)&z.exit5.between(lo,hi-1)].copy()
        x['fall']=(x.r5<0)&(x.r20<x.r5)&(x.r20<=-.10)
        x['loss']=x.r20<=-.10
        x['win']=x.r20>0
        means=lambda b:b.groupby('date')[['r20','fall','win','loss']].mean()
        base=means(x)
        for n,m in [('原池',x.date>0),('未知',~x.valid),('标记',x.risk==1),('保留',x.risk==0),('仅资料全且通过',x.valid&(x.risk==0)),('剔除营收降',~x.sales),('剔除利润差',~x.profit),('剔除现金差',~x.cash),('三项全过',x.valid&(x['count']==0))]:
            b=x[m];v=means(b)
            diff=(v-base).dropna()
            rows.append([stage,n,len(b),len(v),b.win.mean(),b.r20.mean(),b.r20.quantile(.05),v.r20.mean(),v.fall.mean(),v.loss.mean(),diff.r20.mean(),diff.fall.mean()])
    out=pd.DataFrame(rows,columns='阶段 方案 笔数 周数 逐笔胜率 逐笔均值 逐笔下5分位 等周收益 等周持续跌 等周亏10 同周收益差 同周持续跌差'.split())
    z[['symbol','date','risk']].to_csv('risk.csv',index=False)
    z.to_csv('audit.csv.gz',index=False)
    out.to_csv('summary.csv',index=False)
    print('events',len(z),'risk',z.risk.sum(),'unknown',sum(~z.valid),flush=True)
    print(out.round(5).to_string(index=False))
    print(z[z.date==z.date.max()][['symbol','valid','risk','sales','profit','cash']].to_string(index=False))
if __name__=='__main__':main()
