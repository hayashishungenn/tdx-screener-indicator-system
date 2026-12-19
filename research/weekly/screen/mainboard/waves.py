# -*- coding: utf-8 -*-
"""严格艾略特波浪：收盘 ZigZag 枢轴 + 五项硬规则推动浪 + ABC 调整校验。

硬规则：
  浪2不破浪1起点；浪3越过浪1终点；浪3非最短；浪4不重叠浪1；
  浪1/3/5不全延长（延长=长度>1.618×其余两浪较短者）。
  推动浪后 ABC：B 不越 A 起点（不破5浪端）；C 越过 A 终点。
ZigZag（ATR14×3，限制4%–12%）只作摆动切割。
"""
from __future__ import annotations

import bars as cl


def evaluate_impulse(p):
    types = [x["type"] for x in p]
    up = types[0] == "L"
    expected = ["L", "H", "L", "H", "L", "H"] if up else ["H", "L", "H", "L", "H", "L"]
    info = dict(up=up, valid=False, checks={}, waves={}, ratios={})
    if types != expected:
        info["checks"] = {"枢轴交替": False}
        return False, info
    p0, p1, p2, p3, p4, p5 = p
    if up:
        w1 = p1["price"] - p0["price"]
        w2 = p1["price"] - p2["price"]
        w3 = p3["price"] - p2["price"]
        w4 = p3["price"] - p4["price"]
        w5 = p5["price"] - p4["price"]
        checks = {
            "浪2不破浪1起点": p2["price"] > p0["price"] + 1e-9,
            "浪3越过浪1终点": p3["price"] > p1["price"] + 1e-9,
            "浪3非最短": w3 >= min(w1, w5) - 1e-9,
            "浪4不重叠浪1": p4["price"] > p1["price"] + 1e-9,
        }
        truncated = p5["price"] < p3["price"] - 1e-9
    else:
        w1 = p0["price"] - p1["price"]
        w2 = p2["price"] - p1["price"]
        w3 = p2["price"] - p3["price"]
        w4 = p4["price"] - p3["price"]
        w5 = p4["price"] - p5["price"]
        checks = {
            "浪2不破浪1起点": p2["price"] < p0["price"] - 1e-9,
            "浪3越过浪1终点": p3["price"] < p1["price"] - 1e-9,
            "浪3非最短": w3 >= min(w1, w5) - 1e-9,
            "浪4不重叠浪1": p4["price"] < p1["price"] - 1e-9,
        }
        truncated = p5["price"] > p3["price"] + 1e-9
    ext = []
    for i, w in enumerate((w1, w3, w5)):
        others = [x for j, x in enumerate((w1, w3, w5)) if j != i]
        ext.append(w > 1.618 * min(others) + 1e-9)
    checks["浪1/3/5不全延长"] = not all(ext)
    valid = all(checks.values()) and min(w1, w2, w3, w4, w5) > 0
    ratios = dict(
        w2_retr=(w2 / w1) if w1 else None,
        w3_w1=(w3 / w1) if w1 else None,
        w4_retr=(w4 / w3) if w3 else None,
        w5_w1=(w5 / w1) if w1 else None,
        w3_w1_fib=round(w3 / w1, 3) if w1 else None,
    )
    info.update(valid=valid, checks=checks, waves=dict(w1=w1, w2=w2, w3=w3, w4=w4, w5=w5),
                ratios=ratios, truncated=bool(truncated))
    if valid:
        if up:
            retr = [round(p5["price"] - r * (p5["price"] - p0["price"]), 2) for r in (0.382, 0.5, 0.618, 0.786)]
        else:
            retr = [round(p5["price"] + r * (p0["price"] - p5["price"]), 2) for r in (0.382, 0.5, 0.618, 0.786)]
        info.update(fib_retr=retr, hard_inv=p0["price"], ref_inv=p4["price"],
                    start_i=p0["idx"], end_i=p5["idx"], p=p)
    return valid, info


def evaluate_abc(p5, tail):
    up_impulse = p5["type"] == "H"  # 向上推动浪结束于 H，随后 ABC 向下：L,H,L
    a, b, c = tail[0], tail[1], tail[2]
    types = [a["type"], b["type"], c["type"]]
    if up_impulse:
        if types != ["L", "H", "L"]:
            return False, dict(valid=False, checks={})
        checks = {
            "B不破5浪顶": b["price"] < p5["price"] - 1e-9,
            "C跌破A低点": c["price"] < a["price"] - 1e-9,
        }
    else:
        if types != ["H", "L", "H"]:
            return False, dict(valid=False, checks={})
        checks = {
            "B不破5浪底": b["price"] > p5["price"] + 1e-9,
            "C升破A高点": c["price"] > a["price"] + 1e-9,
        }
    valid = all(checks.values())
    return valid, dict(valid=valid, checks=checks, A=a, B=b, C=c, p5=p5)


def strict_wave(rows, label="daily"):
    n = len(rows)
    out = dict(label=label, n=len(rows), threshold=None, pivots=[], pending=None,
               main=None, alt=None, abc=None, status="no_data", diagnostic=None,
               hard_rule_note="")
    if n < 60:
        out["status"] = "insufficient"
        out["hard_rule_note"] = f"K线{n}<60，结构不足"
        return out
    thr = float(min(max(3.0 * cl.atr_pct(rows, 14), 0.04), 0.12))
    pts, pending = cl.zigzag(rows, thr)
    out["threshold"] = round(thr, 4)
    out["pivots"] = pts
    out["pending"] = pending
    valid = []
    for i in range(len(pts) - 5):
        p = pts[i:i + 6]
        ok, info = evaluate_impulse(p)
        if ok:
            valid.append(dict(i=i, info=info, p=p, end_date=p[-1]["date"], start_date=p[0]["date"]))
    out["valid_count"] = len(valid)
    if valid:
        at_end = [v for v in valid if v["i"] + 5 == len(pts) - 1]
        pool = at_end if at_end else valid
        main = max(pool, key=lambda v: (v["end_date"], abs(v["p"][5]["price"] - v["p"][0]["price"])))
        out["main"] = main["info"]
        out["main"]["start_date"] = main["start_date"]
        out["main"]["end_date"] = main["end_date"]
        out["main"]["pivots_after"] = len(pts) - (main["i"] + 6)
        out["main"]["i"] = main["i"]
        alts = [v for v in valid if not (v["i"] == main["i"])]
        if alts:
            alt = max(alts, key=lambda v: (v["end_date"], abs(v["p"][5]["price"] - v["p"][0]["price"])))
            out["alt"] = alt["info"]
            out["alt"]["start_date"] = alt["start_date"]
            out["alt"]["end_date"] = alt["end_date"]
            out["alt"]["pivots_after"] = len(pts) - (alt["i"] + 6)
            out["alt"]["i"] = alt["i"]
        tail = pts[main["i"] + 6:]
        if len(tail) >= 3:
            ok, abc = evaluate_abc(main["p"][5], tail)
            out["abc"] = abc
            if ok:
                p0, p5 = main["p"][0], main["p"][5]
                span = abs(p5["price"] - p0["price"])
                abc["impulse_retr"] = round(abs(p5["price"] - abc["C"]["price"]) / max(span, 1e-9) * 100, 1)
                out["status"] = "impulse_abc"
            else:
                out["status"] = "impulse_abc_unconfirmed"
        elif len(tail) > 0:
            out["status"] = "impulse_wait_abc"
            out["tail_after"] = len(tail)
        else:
            out["status"] = "impulse_complete"
    else:
        out["status"] = "no_valid_impulse"
        if len(pts) >= 6:
            p = pts[-6:]
            ok, info = evaluate_impulse(p)
            out["diagnostic"] = dict(checks=info.get("checks", {}), valid=ok,
                                     start=p[0]["date"], end=p[-1]["date"])
    return out
