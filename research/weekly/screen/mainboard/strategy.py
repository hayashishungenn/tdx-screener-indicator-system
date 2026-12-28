import argparse
import csv
from datetime import datetime
import importlib.util
from pathlib import Path
import sqlite3
import sys

_WEEKLY_DIR = Path(__file__).resolve().parents[2]
if str(_WEEKLY_DIR) not in sys.path:
    sys.path.insert(0, str(_WEEKLY_DIR))

from adjustment import causal_adjust  # noqa: E402
from market_calendar import is_trading_day, load_trading_days, warn_known_closure  # noqa: E402
from pit import (known_financial_date, load_latest_share_capital,
                 parse_f314_date)  # noqa: E402

import bars as cl
import simulate as sim
import waves as sw

ABOVE = {"中枢上方", "中枢上方(远端)"}
GOOD_ZONE = {"中枢内", "中枢上方", "中枢上方(远端)"}
VALID_UP = {"impulse_abc", "impulse_abc_unconfirmed", "impulse_wait_abc", "impulse_complete"}

def ma_stats(closes):
    m5 = sum(closes[-5:]) / 5
    m10 = sum(closes[-10:]) / 10
    m20 = sum(closes[-20:]) / 20
    m60 = sum(closes[-60:]) / 60
    spread = (max(m5, m10, m20, m60) - min(m5, m10, m20, m60)) / min(m5, m10, m20, m60) * 100
    ma20s = [sum(closes[i - 19:i + 1]) / 20 for i in range(19, len(closes))]
    last20 = closes[-20:]
    m20last = ma20s[-20:]
    near = sum(1 for x, m in zip(last20, m20last) if abs(x / m - 1) <= 0.03)
    above = sum(1 for x, m in zip(last20, m20last) if x > m)
    below = 20 - above
    crosses = sum(1 for i in range(1, 20) if (last20[i - 1] - m20last[i - 1]) * (last20[i] - m20last[i]) < 0)
    rising = ma20s[-1] >= ma20s[-6]
    ok = spread <= 8 and near >= 10 and above >= 3 and below >= 3 and crosses >= 2 and rising
    return dict(spread=spread, near=near, above=above, below=below, crosses=crosses, rising=rising, ok=ok,
                m5=m5, m10=m10, m20=m20, m60=m60)


def upward(r, cutoff):
    c, wave = r["chan"], r["wave"]
    trend = c["trend"] or ""
    m = wave.get("main")
    return bool(not trend.startswith("下跌趋势")
                and (trend.startswith("上涨趋势") or c["active_pos"] in ABOVE)
                and m and m.get("up") and wave["status"] in VALID_UP
                and str(m["end_date"]) >= cutoff)


def is_A(d, w, cutoff):
    return upward(d, cutoff) and upward(w, cutoff)


def is_B(d, w, ma):
    if not ma["ok"]:
        return False
    d_trend = (d.get("chan", {}).get("trend") or "")
    w_trend = (w.get("chan", {}).get("trend") or "")
    if str(d_trend).startswith("下跌趋势") or str(w_trend).startswith("下跌趋势"):
        return False
    return w["chan"]["active_pos"] in GOOD_ZONE


def limit_runs(raw, window=180, events=None):
    """检测最近 window 根有效日K内连续>=2个涨停（主板非ST 10%：按除权参考价与四舍五入涨停价）。"""
    sub = raw[-window:]
    if len(sub) < 2:
        return []
    events = sorted(events or [], key=lambda item: item[0])  # 按日期稳定排序，保留同日 seq 顺序
    before = raw[-window - 1] if len(raw) > window else None
    idx = {r["date"]: i for i, r in enumerate(sub)}
    j = 0
    ups = []
    for i, r in enumerate(sub):
        base_date = before["date"] if i == 0 and before else (sub[i - 1]["date"] if i > 0 else None)
        base_close = before["cr"] if i == 0 and before else (sub[i - 1]["cr"] if i > 0 else None)
        if base_close is None:
            continue
        applied = []
        while j < len(events) and events[j][0] <= base_date:
            j += 1
        while j < len(events) and events[j][0] <= r["date"]:
            applied.append((events[j][1], events[j][2]))
            j += 1
        ref = sim.ex_rights_reference(base_close, applied) if applied else base_close
        if ref and r["hr"] and r["cr"] >= r["hr"] and r["cr"] >= sim.limit_price(ref, up=True):
            ups.append((r["date"], round((r["cr"] / ref - 1) * 100, 2)))
    runs = []
    if ups:
        cur = [ups[0]]
        for u in ups[1:]:
            if idx[u[0]] - idx[cur[-1][0]] == 1:
                cur.append(u)
            else:
                runs.append(cur); cur = [u]
        runs.append(cur)
    return [x for x in runs if len(x) >= 2]


def to_cj(rows):
    return [dict(day=cl.to_iso(int(r["date"])), o=float(r["o"]), h=float(r["h"]),
                 l=float(r["l"]), c=float(r["c"]), vol=float(r.get("volume", 0.0))) for r in rows]


def add_ma(rows):
    closes = [r["c"] for r in rows]
    for i, r in enumerate(rows):
        r["ma20"] = round(sum(closes[i - 19:i + 1]) / 20, 4) if i >= 19 else None
        r["ma60"] = round(sum(closes[i - 59:i + 1]) / 60, 4) if i >= 59 else None


def analyze_tf(rows, tf, cj):
    a = cj.analyze(to_cj(rows), tf)
    a["name"] = tf
    for i, r in enumerate(rows):
        r["dif"] = round(float(a["dif"][i]), 5)
        r["dea"] = round(float(a["dea"][i]), 5)
        r["hist"] = round(float(a["hist"][i]), 5)
    add_ma(rows)
    w = sw.strict_wave(rows, tf)
    bp = sorted(a.get("bp", []), key=lambda x: str(x.get("day", "")))
    return dict(rows=rows, chan=dict(
        trend=a.get("trend"), active_pos=a.get("active_pos"), active_zs=a.get("active_zs"),
        bis=a.get("bis", []), segs=a.get("segs", []), zs=a.get("zs", []), zs_seg=a.get("zs_seg", []),
        bp=bp, bp_latest=bp[-6:], n_bi=len(a.get("bis", [])), n_seg=len(a.get("segs", [])),
        n_zs=len(a.get("zs", [])), n_zs_seg=len(a.get("zs_seg", [])),
    ), wave=w, latest=dict(dif=rows[-1]["dif"], dea=rows[-1]["dea"], hist=rows[-1]["hist"]))



def margin_set(path, day):
    with path.open(encoding='utf-8-sig', newline='') as f:
        symbols = {x['symbol'].strip().lower() for x in csv.DictReader(f) if x['date']==str(day)}
    if not all(any(s.startswith(p) for s in symbols) for p in ('sh60','sz00')):
        raise ValueError("需要同日已核验的沪深两市融资买入标的快照")
    return symbols


def cutoff_date(day):
    d = datetime.strptime(str(day), '%Y%m%d')
    return d.replace(year=d.year-2, day=28 if (d.month,d.day)==(2,29) else d.day).strftime('%Y%m%d')


def latest_holder(con, symbol, day):
    """截止日实际可见（avail_date 与财报公告日 f314 统一 known 不晚于 day）的最新正股东户数。"""
    rows = con.execute("""SELECT report_date,avail_date,f314,f242 FROM financials
        WHERE symbol=? AND f242>0 ORDER BY report_date DESC, avail_date DESC""",
        (symbol,)).fetchall()
    for report_date, avail_date, f314, f242 in rows:
        ann = parse_f314_date(f314, report_date)
        known = known_financial_date(avail_date, ann)
        if known is not None and known <= day:
            return (f242,)
    return None


def latest_share_capital(con, symbol, day):
    """Latest visible positive float-share row (gbbq only by default)."""
    return load_latest_share_capital(con, day).get(symbol)


def candidates(con, day, snap, cj):
    con.execute("PRAGMA query_only=ON")
    cutoff = cutoff_date(day)
    starts = {}
    for d in load_trading_days(con, end=day, context="strategy.candidates"):
        starts.setdefault(cl.week_key(d), d)
    if (not starts or not is_trading_day(con, day, context="strategy.candidates")
            or not con.execute("select 1 from daily_prices where date=? limit 1", (day,)).fetchone()):
        raise ValueError("行情未齐")
    stocks = con.execute("""SELECT symbol,code,name,board FROM stocks
        WHERE active_status='active' AND board IN ('SH_MAIN','SZ_MAIN')
        AND name NOT LIKE '%ST%' AND name NOT LIKE '%退%' ORDER BY symbol""").fetchall()
    cap_map = load_latest_share_capital(con, day)
    for st in stocks:
        sym,code=st['symbol'],st['code']
        cap_row = cap_map.get(sym)
        if not cap_row or not cap_row['float_a_shares'] or cap_row['float_a_shares'] <= 0:
            continue
        holder=latest_holder(con, sym, day)
        if not holder or holder[0]>100000:
            continue
        raw = con.execute(
            """SELECT date,open_raw,high_raw,low_raw,close_raw,volume_shares,amount_yuan
               FROM daily_prices WHERE symbol=? AND date<=? AND volume_shares>0 ORDER BY date DESC LIMIT 2200""",
            (sym, day)).fetchall()[::-1]
        if not raw or int(raw[-1]["date"]) != day:
            continue
        raw_dates = [int(x["date"]) for x in raw]
        events = con.execute("""SELECT date,m_factor,c_amount FROM adjust_events
            WHERE symbol=? AND date>? AND date<=? ORDER BY date,seq""",
            (sym, raw_dates[0], day)).fetchall()
        ev_list = [tuple(x) for x in events]
        adj = causal_adjust(
            raw_dates,
            [x["open_raw"] for x in raw], [x["high_raw"] for x in raw],
            [x["low_raw"] for x in raw], [x["close_raw"] for x in raw], ev_list,
        )
        rows = [dict(date=raw_dates[i], o=adj["open_adj"][i] / 100, h=adj["high_adj"][i] / 100,
                     l=adj["low_adj"][i] / 100, c=adj["close_adj"][i] / 100,
                     volume=float(raw[i]["volume_shares"] or 0), amount=float(raw[i]["amount_yuan"] or 0),
                     cr=int(raw[i]["close_raw"] or 0), hr=int(raw[i]["high_raw"] or 0),
                     ref=int(adj["ref_raw"][i])) for i in range(len(raw))]
        if not rows or rows[-1]["date"] != day or len(rows) < 260:
            continue
        mv=rows[-1]['cr']/100*cap_row['float_a_shares']
        if rows[-1]['cr']<300 or not 0<mv<=300e8:
            continue
        if limit_runs(rows, events=ev_list):
            continue
        wk=cl.build_weekly(rows)
        if wk[0]['start_date']>starts.get(wk[0]['week'],wk[0]['start_date']):
            wk=wk[1:]
        w_rows = [dict(date=int(x["date"]), o=x["o"], h=x["h"], l=x["l"], c=x["c"],
                       volume=x["volume"], amount=x["amount"], week=x["week"]) for x in wk]
        d_all = rows[-500:]
        w_all = w_rows[-300:]

        weekly = analyze_tf(w_all, "weekly", cj)
        ma = ma_stats([x["c"] for x in d_all])
        if not upward(weekly, cutoff) and not ma["ok"]:
            continue
        daily = analyze_tf(d_all,"daily",cj)
        A = is_A(daily,weekly,cutoff)
        B = is_B(daily,weekly,ma)
        if not (A or B):
            continue
        closes = [r["c"] for r in d_all]
        last = d_all[-1]
        hi250 = max(r["h"] for r in d_all[-250:])

        volume = [x["volume"] for x in d_all[-25:]]
        recent = cl.to_iso(d_all[-20]["date"])
        holders = float(holder[0]) if holder and holder[0] else 0.0

        res = dict(
            float_yuan=mv, symbol=sym, code=code, name=st["name"], board=st["board"],
            close=round(last["c"], 2),
            volume_ratio=4 * sum(volume[-5:]) / sum(volume[:-5]),
            daily_position=daily["chan"]["active_pos"],
            sell3_20=any(x["type"] == "三卖" and x["day"] >= recent for x in daily["chan"]["bp"]),
            chg20=round((last["c"] / closes[-21] - 1) * 100, 2), chg60=round((last["c"] / closes[-61] - 1) * 100, 2),
            dist_high=round((last["c"] / hi250 - 1) * 100, 2),
            circ_yi=round(mv / 1e8, 1), holders=int(round(holders)),
            margin=sym in snap, ma=ma, is_A=A, is_B=B,
            fit_type=("A+B" if (A and B) else ("A 日周双向上" if A else ("B 均线揉搓" if B else "未分类"))),
            daily=daily, weekly=weekly,
        )

        yield res


def select(con, day, snap, cj):
    con.execute("PRAGMA query_only=ON")
    con.row_factory=sqlite3.Row
    ranked=sorted(candidates(con,day,snap,cj),key=lambda x:(x['margin'],x['float_yuan'],x['code']))[:50]
    for i,x in enumerate(ranked,1):
        x['rank']=i
    return ranked


def export(data, path):
    codes=[x['code'] for x in data]
    if len(set(codes))!=len(codes) or len(codes)>50:
        raise ValueError('名单重复或超限')
    txt=''.join(c+'\r\n' for c in codes).encode('ascii')
    sel=bytes([len(codes)+1,0])+b''.join(bytes([7,33 if c.startswith('6') else 17])+c.encode('ascii') for c in codes)
    path.with_suffix('.txt').write_bytes(txt)
    path.with_suffix('.sel').write_bytes(sel)
    with path.with_suffix('.csv').open('w',encoding='utf-8',newline='') as f:
        cols='rank symbol code name fit_type margin float_yuan holders close volume_ratio daily_position sell3_20'.split()
        w=csv.DictWriter(f,fieldnames=cols,extrasaction='ignore')
        w.writeheader()
        w.writerows(data)


def main():
    parser=argparse.ArgumentParser()
    for key in ('db','margin','core','out'):
        parser.add_argument('--'+key,required=True,type=Path)
    parser.add_argument('--asof',type=int,required=True)
    parser.add_argument('--pdf',action='store_true')
    args=parser.parse_args()
    spec=importlib.util.spec_from_file_location('chan_core',args.core)
    core=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(core)
    snap=margin_set(args.margin,args.asof)
    con=sqlite3.connect(args.db.resolve().as_uri()+'?mode=ro',uri=True)
    con.execute("PRAGMA query_only=ON")
    try:
        data=select(con,args.asof,snap,core)
    finally:
        con.close()
    if not data:
        raise SystemExit('无合格股票，未生成名单')
    folder=args.out/str(args.asof)
    folder.mkdir(parents=True,exist_ok=False)
    path=folder/f'{args.asof}_主板日周双向上非ST_{len(data)}只'
    export(data,path)
    print(path, '缺口',50-len(data),flush=True)
    if args.pdf and len(data)==50:
        from atlas import render
        render(data,folder,str(args.asof),cutoff_date(args.asof))


if __name__=='__main__':
    main()
