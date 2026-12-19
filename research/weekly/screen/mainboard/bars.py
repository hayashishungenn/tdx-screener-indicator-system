from datetime import datetime
from functools import cache
import numpy as np


@cache
def week_key(date_int: int) -> str:
    d = datetime.strptime(str(date_int), "%Y%m%d").date()
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def build_weekly(daily):

    out = []
    cur = None
    for r in daily:
        k = week_key(r["date"])
        if cur is None or cur["week"] != k:
            if cur is not None:
                out.append(cur)
            cur = dict(week=k, start_date=r["date"], date=r["date"], last_date=r["date"],
                       o=r["o"], h=r["h"], l=r["l"], c=r["c"], amount=r["amount"], volume=r["volume"],
                       n_days=1)
        else:
            cur["h"] = max(cur["h"], r["h"])
            cur["l"] = min(cur["l"], r["l"])
            cur["c"] = r["c"]
            cur["amount"] += r["amount"]
            cur["volume"] += r["volume"]
            cur["date"] = r["date"]
            cur["last_date"] = r["date"]
            cur["n_days"] += 1
    if cur is not None:
        out.append(cur)
    return out


def atr_pct(rows, n=14):
    if len(rows) < n + 1:
        trs = [abs(r["h"] - r["l"]) / max(r["c"], 1e-9) for r in rows]
        return float(np.mean(trs)) if trs else 0.02
    trs = []
    for i in range(len(rows) - n, len(rows)):
        pc = rows[i - 1]["c"]
        trs.append(max(rows[i]["h"] - rows[i]["l"], abs(rows[i]["h"] - pc), abs(rows[i]["l"] - pc)) / max(pc, 1e-9))
    return float(np.mean(trs))


def zigzag(rows, thr):
    """收盘价 ZigZag（避免同一根K线同时产生顶、底两个枢轴）。
    返回 (confirmed_pivots, pending_tail)：confirmed 为已确认的交替高低点，pending 为右端未确认极值。
    确认规则：自最近极值收盘反向变动 >= thr 才确认极值；枢轴价格取极值当日收盘价。
    """
    if len(rows) < 3:
        return [], None
    pts = []
    # 以第一根收盘为双向候选
    hi_i, hi_p = 0, rows[0]["c"]
    lo_i, lo_p = 0, rows[0]["c"]
    state = None
    for i in range(1, len(rows)):
        c = rows[i]["c"]
        if state is None:
            if c > hi_p:
                hi_i, hi_p = i, c
            if c < lo_p:
                lo_i, lo_p = i, c
            if c >= lo_p * (1 + thr):
                pts.append(dict(idx=lo_i, date=rows[lo_i]["date"], price=lo_p, type="L"))
                state = "up"
                hi_i, hi_p = i, c
            elif c <= hi_p * (1 - thr):
                pts.append(dict(idx=hi_i, date=rows[hi_i]["date"], price=hi_p, type="H"))
                state = "down"
                lo_i, lo_p = i, c
        elif state == "up":
            if c > hi_p:
                hi_i, hi_p = i, c
            elif c <= hi_p * (1 - thr):
                pts.append(dict(idx=hi_i, date=rows[hi_i]["date"], price=hi_p, type="H"))
                state = "down"
                lo_i, lo_p = i, c
        else:
            if c < lo_p:
                lo_i, lo_p = i, c
            elif c >= lo_p * (1 + thr):
                pts.append(dict(idx=lo_i, date=rows[lo_i]["date"], price=lo_p, type="L"))
                state = "up"
                hi_i, hi_p = i, c
    pending = None
    if state == "up" and hi_i > (pts[-1]["idx"] if pts else -1):
        pending = dict(idx=hi_i, date=rows[hi_i]["date"], price=hi_p, type="H")
    elif state == "down" and lo_i > (pts[-1]["idx"] if pts else -1):
        pending = dict(idx=lo_i, date=rows[lo_i]["date"], price=lo_p, type="L")
    if pending and pts and pending["idx"] <= pts[-1]["idx"]:
        pending = None
    return pts, pending



@cache
def to_iso(d: int) -> str:
    s = str(d)
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
