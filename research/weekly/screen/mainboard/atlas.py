import bisect
import collections
import html
import re
import subprocess
import unicodedata
import pymupdf as pdf

W, H = 842, 473
INK = "#0f172a"
SUB = "#64748b"
LINE = "#e2e8f0"
RED = "#dc2626"
GREEN = "#16a34a"
PURPLE = "#7c3aed"
BLUE = "#2563eb"
ORANGE = "#d97706"
CYAN = "#0e7490"
GOLD = "#ca8a04"
WGREEN = "#15803d"
FONT = "Microsoft YaHei"


def esc(s):
    return html.escape(str(s), quote=True)


def T(x, y, text, fs=8, fill=INK, anchor="start", weight="400", opacity=None):
    o = f' opacity="{opacity}"' if opacity is not None else ""
    return (f'<text x="{x:.2f}" y="{y:.2f}" font-family="{FONT}" font-size="{fs:.2f}" '
            f'fill="{fill}" text-anchor="{anchor}" font-weight="{weight}"{o}>{esc(text)}</text>')


def R(x, y, w, h, fill="none", stroke=None, sw=0.6, rx=0, fop=None, sop=None, dash=None):
    a = f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" fill="{fill}"'
    if fop is not None: a += f' fill-opacity="{fop}"'
    if stroke: a += f' stroke="{stroke}" stroke-width="{sw}"'
    if sop is not None: a += f' stroke-opacity="{sop}"'
    if rx: a += f' rx="{rx}"'
    if dash: a += f' stroke-dasharray="{dash}"'
    return a + "/>"


def L(x1, y1, x2, y2, stroke, sw=0.8, dash=None, opacity=None, extra=""):
    a = f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{stroke}" stroke-width="{sw}"'
    if dash: a += f' stroke-dasharray="{dash}"'
    if opacity is not None: a += f' stroke-opacity="{opacity}"'
    return a + f' {extra}/>'


def poly(points, stroke, sw=1.0, fill="none", dash=None, opacity=None, extra=""):
    pts = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    a = f'<polyline points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="round" stroke-linecap="round"'
    if dash: a += f' stroke-dasharray="{dash}"'
    if opacity is not None: a += f' stroke-opacity="{opacity}"'
    return a + f' {extra}/>'


def circle(x, y, r, fill="none", stroke=None, sw=0.7, fop=None):
    a = f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{r:.2f}" fill="{fill}"'
    if fop is not None: a += f' fill-opacity="{fop}"'
    if stroke: a += f' stroke="{stroke}" stroke-width="{sw}"'
    return a + "/>"


def tri(points, fill, stroke=None, sw=0.5):
    pts = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    return f'<polygon points="{pts}" fill="{fill}" stroke="{stroke or fill}" stroke-width="{sw}"/>'


def text_width(s, fs):
    total = 0.0
    for ch in str(s):
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            total += fs
        elif ch in "，。；：（）“”‘’｜、·—":
            total += fs * 0.95
        elif ch.isupper():
            total += fs * 0.64
        else:
            total += fs * 0.54
    return total


def wrap(text, width, fs):
    lines, cur, curw = [], "", 0.0
    for ch in str(text):
        if ch == "\n":
            lines.append(cur); cur, curw = "", 0.0; continue
        cw = text_width(ch, fs)
        if cur and curw + cw > width:
            # avoid leading punctuation
            if ch in "，。；：、）｜":
                cur += ch; lines.append(cur); cur, curw = "", 0.0; continue
            lines.append(cur); cur, curw = ch, cw
        else:
            cur += ch; curw += cw
    if cur or not lines:
        lines.append(cur)
    return lines


def fmtp(v):
    if v is None: return "—"
    try:
        v = float(v)
    except Exception:
        return str(v)
    return f"{v:.2f}" if abs(v) < 1000 else f"{v:.1f}"


def pct(v):
    if v is None: return "—"
    return f"{v:+.2f}%"


def iso(d):
    s = str(d)
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) == 8 and s.isdigit() else s


def short_trend(t):
    return str(t or "").split("(")[0]


def trend_badge(trend):
    t = str(trend or "")
    if t.startswith("上涨"):
        return "#fee2e2", "#b91c1c"
    if t.startswith("下跌"):
        return "#d1fae5", "#047857"
    return "#f1f5f9", "#334155"


def bp_stats(chan):
    cnt = collections.Counter(str(b.get("type", "")) for b in chan.get("bp", []))
    confirmed = [(k, cnt[k]) for k in ("一买", "二买", "三买", "一卖", "二卖", "三卖") if cnt.get(k)]
    failed = [(k, v) for k, v in sorted(cnt.items()) if "失败" in k]
    return confirmed, failed, cnt


def bp_lines(chan, n=2):
    bps = list(chan.get("bp_latest", []))[-n:][::-1]
    out = []
    for b in bps:
        day = iso(b.get("day", ""))
        out.append(f"{day} {b.get('type','')} @{fmtp(b.get('val'))}" + (f"（{b.get('note','')}）" if b.get("note") else ""))
    return out


def wave_pattern(w):
    m = w.get("main")
    if not m:
        return "无合规推动浪（最近窗口未通过五项硬规则）"
    s = f"{'向上' if m.get('up') else '向下'}推动浪 1-2-3-4-5（{iso(m.get('start_date'))}~{iso(m.get('end_date'))}，其后{m.get('pivots_after', 0)}枢轴）"
    if m.get("truncated"):
        s += "｜5浪截短"
    return s


def wave_status(w):
    st = w.get("status")
    if st == "impulse_abc":
        abc = w.get("abc") or {}
        return f"推动浪后 ABC 调整硬规则通过（回撤 {abc.get('impulse_retr','—')}%）"
    if st == "impulse_abc_unconfirmed":
        return "推动浪后调整未通过 ABC 硬规则（可能为平台/三角/联合型）"
    if st == "impulse_wait_abc":
        return f"推动浪后仅 {w.get('tail_after', 0)} 个枢轴，ABC 待确认"
    if st == "impulse_complete":
        return "推动浪完成，后续尚未形成 ABC 结构"
    if st == "no_valid_impulse":
        return "最近6枢轴未通过硬规则；仅保留摆动枢轴，不标1-5浪"
    return str(st or "无数据")


def chan_read(chan):
    t = str(chan.get("trend") or "")
    pos = str(chan.get("active_pos") or "")
    if t.startswith("上涨"):
        return f"结构向上；价在活动中枢{pos}，关注回中枢后的方向选择"
    if t.startswith("下跌"):
        return f"价回中枢的下跌结构；价在活动中枢{pos}，偏弱"
    if t.startswith("盘整"):
        return "中枢震荡/扩张，方向待选择"
    if "上方" in pos:
        return f"价在活动中枢上方，结构偏强，等待趋势确认"
    if "下方" in pos:
        return f"价在活动中枢下方，结构偏弱，等待回到中枢"
    return "价在活动中枢内震荡，等待离开段方向"


def card(svg, x, y, w, h, title, accent, lines, overflows):
    svg.append(R(x, y, w, h, "#f8fafc", LINE, 0.6, 3))
    svg.append(R(x, y, 3, h, accent, rx=1.5))
    svg.append(T(x + 10, y + 13, title, 7.8, accent, weight="700"))
    top = y + 24.0
    avail = h - 24.0 - 4.0
    chosen = None
    for fs in (6.7, 6.4, 6.1, 5.8):
        lh = fs * 1.32
        wrapped = []
        for ln in lines:
            wrapped.extend(wrap(ln, w - 18, fs))
        if len(wrapped) * lh <= avail + 0.01:
            chosen = (fs, lh, wrapped)
            break
    if chosen is None:
        fs = 5.8; lh = fs * 1.32
        wrapped = []
        for ln in lines:
            wrapped.extend(wrap(ln, w - 18, fs))
        maxn = int(avail // lh)
        wrapped = wrapped[:maxn]
        if wrapped:
            wrapped[-1] = wrapped[-1][:-1] + "…"
        chosen = (fs, lh, wrapped)
        overflows.append((title, len(wrapped)))
    fs, lh, wrapped = chosen
    yy = top + fs * 0.92
    for ln in wrapped:
        svg.append(T(x + 10, yy, ln, fs, "#334155"))
        yy += lh


# ------------------------------------------------------------------ chart page
def chart_page(res, tf, page_no, total_pages, overflows, day, cutoff):
    d = res[tf]
    rows_all = d["rows"]
    show_n = 180 if tf == "daily" else 120
    show = rows_all[-show_n:]
    show_start = len(rows_all) - len(show)
    n = len(show)
    chan = d["chan"]; wave = d["wave"]
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}pt" height="{H}pt" viewBox="0 0 {W} {H}">',
           R(0, 0, W, H, "#ffffff")]
    label = "日K" if tf == "daily" else "周K"
    # header
    title = f"{res['name']} {res['code']} · 主板 · 最终复选 第 {res['rank']:02d}/50 名 · {label} 严格缠论波浪分析"
    svg.append(T(24, 22, title, 14.2, INK, weight="700"))
    svg.append(T(818, 18, f"第 {page_no:03d}/{total_pages} 页", 8.2, SUB, anchor="end"))
    bg, fg = trend_badge(chan.get("trend"))
    badge = f"{label} · {short_trend(chan.get('trend'))}"
    bw = max(86, text_width(badge, 8) + 18)
    svg.append(R(818 - bw, 25, bw, 18, bg, rx=4))
    svg.append(T(818 - bw / 2, 37.2, badge, 8, fg, anchor="middle", weight="700"))
    margin_txt = "两融" if res["margin"] else "非两融"
    meta = (f"收盘 {res['close']:.2f} ｜ 20日 {pct(res['chg20'])} ｜ 60日 {pct(res['chg60'])} ｜ 距250日高 {pct(res['dist_high'])} "
            f"｜ 流通市值 {res['circ_yi']:.1f}亿 ｜ 股东 {res['holders']:,}户 ｜ {margin_txt} ｜ 复选类型 {res['fit_type']}")
    svg.append(T(24, 40, meta, 7.8, "#475569"))
    svg.append(L(24, 49, 818, 49, LINE, 0.7))
    legend = ("主图：K线(前复权) ｜ 黑细线：新笔 ｜ 青线：已完成线段 ｜ 橙框：严格中枢 ｜ 橙虚线：ZigZag ｜ "
              "金线：主选1-5浪 ｜ 绿线：ABC ｜ 红/绿三角：严格买卖点")
    svg.append(T(24, 59.5, legend, 6.3, SUB))

    # geometry
    px0, px1 = 38.0, 788.0
    py0, py1 = 72.0, 268.0
    vy0, vy1 = 276.0, 308.0
    my0, my1 = 316.0, 347.0
    svg.append(R(24, 66, 794, py1 - 66 + 3, "#ffffff", LINE, 0.6, 2))
    # grid + y scale
    lo = min(r["l"] for r in show); hi = max(r["h"] for r in show)
    for r in show:
        for k in ("ma20", "ma60"):
            if r.get(k) is not None:
                lo = min(lo, r[k]); hi = max(hi, r[k])
    span = max(hi - lo, 1e-6)
    lo -= span * 0.06; hi += span * 0.06
    def X(i):
        return px0 + (i + 0.5) * (px1 - px0) / n if n else px0
    def Y(p):
        return py1 - (p - lo) / (hi - lo) * (py1 - py0)
    for k in range(5):
        p = hi - (hi - lo) * k / 4
        yy = Y(p)
        svg.append(L(px0, yy, px1, yy, LINE, 0.45, dash="2 3"))
        svg.append(T(px1 + 4, yy + 2.4, fmtp(p), 6.2, SUB))
    # clip
    cid = f"clip{tf}{res['rank']}"
    svg.append(f'<defs><clipPath id="{cid}"><rect x="{px0:.1f}" y="{py0:.1f}" width="{px1-px0:.1f}" height="{py1-py0:.1f}"/></clipPath></defs>')
    svg.append(f'<g clip-path="url(#{cid})">')
    dates = [int(r["date"]) for r in show]
    def date_to_int(s):
        return int(str(s).replace("-", ""))
    def idx_of_date(ds):
        di = date_to_int(ds)
        j = bisect.bisect_left(dates, di)
        if j < n and dates[j] == di:
            return j
        if j >= n: return n - 1
        if j <= 0: return 0
        return j if abs(dates[j] - di) <= abs(dates[j - 1] - di) else j - 1

    def in_visible(ds1, ds2):
        return not (date_to_int(ds2) < dates[0] or date_to_int(ds1) > dates[-1])

    # centers (strict zs)
    az = chan.get("active_zs") or {}
    for z in chan.get("zs", []):
        if not in_visible(z.get("start"), z.get("end")):
            continue
        i1 = 0 if date_to_int(z["start"]) < dates[0] else idx_of_date(z["start"])
        i2 = n - 1 if date_to_int(z["end"]) > dates[-1] else idx_of_date(z["end"])
        x1, x2 = X(max(0, i1 - 0.4)), X(min(n - 1, i2 + 0.4))
        isactive = bool(az) and all(z.get(k) == az.get(k) for k in ("start", "end", "ZD", "ZG"))
        if isactive:
            yzd, yzg = Y(z["ZD"]), Y(z["ZG"])
            svg.append(R(x1, yzg, max(2.0, x2 - x1), max(1.5, yzd - yzg), ORANGE, ORANGE, 1.2, 0, 0.10, 0.95))
            svg.append(T(x1 + 2, yzg - 2, f"ZG {fmtp(z['ZG'])}", 5.5, ORANGE, weight="700"))
            svg.append(T(x1 + 2, yzd + 7, f"ZD {fmtp(z['ZD'])}", 5.5, ORANGE, weight="700"))
        else:
            yzd, yzg = Y(z["ZD"]), Y(z["ZG"])
            svg.append(R(x1, yzg, max(1.5, x2 - x1), max(1.0, yzd - yzg), "none", ORANGE, 0.55, 0, None, 0.55))
    # zigzag dashed + pivots
    pts = wave.get("pivots") or []
    vz = []
    for p in pts:
        if show_start <= p["idx"] < show_start + n:
            vz.append((p["idx"] - show_start, Y(p["price"])))
    if len(vz) >= 2:
        svg.append(poly(vz, ORANGE, 0.7, dash="2 2", opacity=0.65))
    for j, yy in vz:
        svg.append(circle(X(j), yy, 1.25, "#ffffff", ORANGE, 0.7))
    # bi
    for b in chan.get("bis", []):
        if not in_visible(b.get("start"), b.get("end")):
            continue
        j1 = 0 if date_to_int(b["start"]) < dates[0] else idx_of_date(b["start"])
        j2 = n - 1 if date_to_int(b["end"]) > dates[-1] else idx_of_date(b["end"])
        svg.append(L(X(j1), Y(b["start_val"]), X(j2), Y(b["end_val"]), "#334155", 0.7, opacity=0.85))
    # completed segments cyan
    for s in chan.get("segs", []):
        if not in_visible(s.get("start"), s.get("end")):
            continue
        j1 = 0 if date_to_int(s["start"]) < dates[0] else idx_of_date(s["start"])
        j2 = n - 1 if date_to_int(s["end"]) > dates[-1] else idx_of_date(s["end"])
        svg.append(L(X(j1), Y(s["start_val"]), X(j2), Y(s["end_val"]), CYAN, 1.7))
    # candles
    step = (px1 - px0) / n
    cw = max(0.9, min(3.2, step * 0.62))
    for i, r in enumerate(show):
        x = X(i); up = r["c"] >= r["o"]
        col = RED if up else GREEN
        svg.append(L(x, Y(r["h"]), x, Y(r["l"]), col, 0.55))
        yo, yc = Y(r["o"]), Y(r["c"])
        top, bot = min(yo, yc), max(yo, yc)
        bh = max(0.45, bot - top)
        if up:
            svg.append(R(x - cw / 2, top, cw, bh, "#ffffff", col, 0.55))
        else:
            svg.append(R(x - cw / 2, top, cw, bh, col, col, 0.45))
    # MAs
    for k, col in (("ma20", PURPLE), ("ma60", BLUE)):
        seg = []
        for i, r in enumerate(show):
            v = r.get(k)
            if v is None:
                if len(seg) >= 2: svg.append(poly(seg, col, 0.85))
                seg = []
            else:
                seg.append((X(i), Y(v)))
        if len(seg) >= 2: svg.append(poly(seg, col, 0.85))
    # main wave + ABC
    def pivot_xy(p):
        j = p.get("idx")
        if j is None:
            return None
        jj = j - show_start
        if 0 <= jj < n:
            return X(jj), Y(p["price"]), jj
        return None
    main = wave.get("main")
    if main:
        pts_main = []
        labels = []
        for k, p in enumerate(main.get("p", [])):
            xy = pivot_xy(p)
            if xy:
                pts_main.append((xy[0], xy[1]))
                labels.append((xy[0], xy[1], str(k), p["type"]))
        if len(pts_main) >= 2:
            svg.append(poly(pts_main, GOLD, 1.7))
        for x, y, lab, typ in labels:
            off = -4.5 if typ == "H" else 8.5
            svg.append(T(x, y + off, lab, 6.4, GOLD, anchor="middle", weight="700"))
    abc = wave.get("abc") or {}
    if abc and main:
        a_pts = []
        p5 = main.get("p", [])[-1] if main.get("p") else None
        for obj in ([p5] if p5 else []) + [abc.get("A"), abc.get("B"), abc.get("C")]:
            if not obj: continue
            xy = pivot_xy(obj)
            if xy: a_pts.append((xy[0], xy[1]))
        if len(a_pts) >= 2:
            svg.append(poly(a_pts, WGREEN if abc.get("valid") else "#4ade80", 1.35, dash=None if abc.get("valid") else "3 2"))
        for lab, obj in (("A", abc.get("A")), ("B", abc.get("B")), ("C", abc.get("C"))):
            if not obj: continue
            xy = pivot_xy(obj)
            if xy:
                off = -4.5 if obj.get("type") == "H" else 8.5
                svg.append(T(xy[0], xy[1] + off, lab, 6.2, WGREEN, anchor="middle", weight="700"))
    # buy/sell points (confirmed)
    confirmed_types = {"一买": "1B", "二买": "2B", "三买": "3B", "一卖": "1S", "二卖": "2S", "三卖": "3S"}
    shown_bp = 0
    for b in reversed(chan.get("bp", [])):
        typ = str(b.get("type", ""))
        if typ not in confirmed_types: continue
        ds = date_to_int(b.get("day", ""))
        if ds < dates[0] or ds > dates[-1]: continue
        j = idx_of_date(b.get("day")); x = X(j); y = Y(float(b.get("val", 0)))
        if typ.endswith("买"):
            svg.append(tri([(x, y + 1.2), (x - 3.1, y + 6.8), (x + 3.1, y + 6.8)], RED))
            svg.append(T(x, y + 14.5, confirmed_types[typ], 5.3, RED, anchor="middle", weight="700"))
        else:
            svg.append(tri([(x, y - 1.2), (x - 3.1, y - 6.8), (x + 3.1, y - 6.8)], GREEN))
            svg.append(T(x, y - 9.5, confirmed_types[typ], 5.3, GREEN, anchor="middle", weight="700"))
        shown_bp += 1
        if shown_bp >= 4: break
    svg.append("</g>")
    # corner title inside panel
    if tf == "daily":
        svg.append(T(px0 + 2, py0 + 9, f"日K 前复权 ｜ 分析500根 ｜ 展示180根", 6.1, "#94a3b8"))
    else:
        svg.append(T(px0 + 2, py0 + 9, f"周K 前复权(ISO周) ｜ 分析300周 ｜ 展示120周", 6.1, "#94a3b8"))

    # volume subchart
    svg.append(R(24, 272, 794, 39, "#ffffff", LINE, 0.5, 2))
    vmax = max((r["volume"] for r in show), default=1.0) or 1.0
    avg20 = sum(r["volume"] for r in show[-20:]) / max(1, len(show[-20:]))
    svg.append(T(px0 + 2, 281.2, f"成交量(万股) 最新 {show[-1]['volume']/10000:.1f} ｜ 20日均 {avg20/10000:.1f}", 6.1, SUB))
    for i, r in enumerate(show):
        hgt = (r["volume"] / vmax) * (vy1 - vy0 - 8)
        x = X(i)
        col = RED if r["c"] >= r["o"] else GREEN
        svg.append(R(x - cw / 2, vy1 - hgt, cw, max(0.3, hgt), col, col, 0.2))
    svg.append(L(px0, vy1, px1, vy1, LINE, 0.5))
    # MACD
    svg.append(R(24, 313, 794, 37, "#ffffff", LINE, 0.5, 2))
    latest = d["latest"]
    svg.append(T(px0 + 2, 321.5, f"MACD(12,26,9) DIF {latest['dif']:+.3f} ｜ DEA {latest['dea']:+.3f} ｜ 柱 {latest['hist']:+.3f}", 6.1, SUB))
    vals = []
    for r in show:
        vals.extend([r["dif"], r["dea"], r["hist"]])
    vmaxm = max(abs(v) for v in vals) or 0.01
    zeros = (my0 + my1) / 2 + 2
    def YM(v): return zeros - v / vmaxm * ((my1 - my0) / 2 - 6)
    svg.append(L(px0, zeros, px1, zeros, "#cbd5e1", 0.4))
    for i, r in enumerate(show):
        x = X(i)
        y0, y1 = YM(0), YM(r["hist"])
        col = RED if r["hist"] >= 0 else GREEN
        svg.append(R(x - cw / 2, min(y0, y1), cw, max(0.4, abs(y1 - y0)), col, col, 0.2))
    for k, col in (("dif", PURPLE), ("dea", BLUE)):
        ptsm = [(X(i), YM(r[k])) for i, r in enumerate(show)]
        svg.append(poly(ptsm, col, 0.8))
    # date ticks under MACD
    tick_idx = sorted(set([0, n // 4, n // 2, 3 * n // 4, n - 1]))
    for i in tick_idx:
        ds = str(dates[i])
        lab = f"{ds[2:4]}-{ds[4:6]}-{ds[6:8]}"
        anchor = "start" if i == 0 else ("end" if i == n - 1 else "middle")
        xx = X(i) if anchor == "middle" else (px0 if i == 0 else px1)
        svg.append(T(xx, 357.5, lab, 6.2, SUB, anchor=anchor))

    # cards
    confirmed, failed, cnt = bp_stats(chan)
    conf_s = " ".join(f"{k}{v}" for k, v in confirmed) or "无"
    fail_s = " ".join(f"{k}{v}" for k, v in failed) or "无"
    az2 = chan.get("active_zs") or {}
    if az2:
        zline = f"活动中枢：{az2.get('kind') or '—'}｜ZD {fmtp(az2.get('ZD'))} ~ ZG {fmtp(az2.get('ZG'))}｜GG {fmtp(az2.get('GG'))} / DD {fmtp(az2.get('DD'))}"
    else:
        zline = "活动中枢：暂无"
    l1 = [
        f"走势：{chan.get('trend')}｜位置：{chan.get('active_pos')}",
        zline,
        f"笔 {chan.get('n_bi')}｜线段 {chan.get('n_seg')}｜笔中枢 {chan.get('n_zs')}｜线段中枢 {chan.get('n_zs_seg')}",
        f"已确认：{conf_s}｜失败/待确认：{fail_s}",
    ]
    bl = bp_lines(chan, 2)
    if bl:
        l1.append("最新记录：" + bl[0])
        if len(bl) > 1: l1.append("前一条：" + bl[1])
    else:
        l1.append("最新记录：本级别暂无买卖点记录")
    l1.append("解读：" + chan_read(chan))
    card(svg, 24, 364, 258, 95, f"严格缠论 · {label}", ORANGE, l1, overflows)

    l2 = [
        f"本级别买卖点统计：{' '.join(f'{k}{v}' for k,v in sorted(cnt.items())) or '无记录'}",
    ] + (["最新：" + bl[0]] if bl else ["最新：暂无记录"]) + (["前一条：" + bl[1]] if len(bl) > 1 else [])
    l2 += [
        "规则：一买/一卖要求前置至少2个同向中枢与力度背驰；",
        "三买/三卖要求回抽不触中枢（ZG/ZD）并校验止跌/滞涨；",
        "失败与待确认信号单列，不混入已确认买卖点。",
    ]
    card(svg, 290, 364, 258, 95, f"严格缠论 · 买卖点/背驰 · {label}", BLUE, l2, overflows)

    ma = res["ma"]
    if res["fit_type"].startswith("B"):
        fitline = (f"复选类型：{res['fit_type']}｜四线极差 {ma['spread']:.2f}%｜MA20±3%内 {ma['near']}日｜"
                   f"上下 {ma['above']}/{ma['below']}日｜穿 {ma['crosses']}次")
    else:
        fitline = f"复选类型：{res['fit_type']}（日周均合规向上推动浪，结束日不早于{iso(cutoff)}）"
    l3 = [fitline, "主选：" + wave_pattern(wave), "形态：" + wave_status(wave)]
    if main:
        l3.append(f"关键位：硬失效 {fmtp(main.get('hard_inv'))}｜参考 {fmtp(main.get('ref_inv'))}｜"
                  f"斐波那契回撤 {('/'.join(fmtp(x) for x in (main.get('fib_retr') or [])[:3]) or '—')}")
        r = main.get("ratios") or {}
        def rr(k):
            v = r.get(k)
            return "—" if v is None else f"{v:.2f}"
        l3.append(f"比例：浪3/浪1 {rr('w3_w1')}｜浪2回撤 {rr('w2_retr')}｜浪4回撤 {rr('w4_retr')}｜浪5/浪1 {rr('w5_w1')}")
        ck = main.get("checks") or {}
        l3.append(f"硬规则：{sum(1 for v in ck.values() if v)}/{len(ck)} 项通过" + ("｜5浪截短" if main.get("truncated") else ""))
    else:
        diag = wave.get("diagnostic") or {}
        ck = diag.get("checks") or {}
        l3.append(f"规则诊断：最近6枢轴 {sum(1 for v in ck.values() if v)}/{len(ck) or 5} 项通过；未形成合规推动浪")
    l3.append(f"摆动阈值 {wave.get('threshold')}｜枢轴 {len(wave.get('pivots') or [])} 个｜主选优先取最近合规窗口")
    card(svg, 556, 364, 262, 95, f"严格波浪 · {label}", WGREEN, l3, overflows)

    svg.append(T(24, 468, f"严格口径：cjohnchen/chanlun-skill V6.7 + 波浪五项硬规则 ｜ 规则化结构记录，不构成投资建议 ｜ 数据截至 {iso(day)} ｜ 本地无分钟线，未做30/5分钟区间套", 5.5, SUB))
    svg.append("</svg>")
    return "\n".join(svg)


# ------------------------------------------------------------------ cover page
def cover_page(data, total_pages, day):
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}pt" height="{H}pt" viewBox="0 0 {W} {H}">',
           R(0, 0, W, H, "#ffffff")]
    svg.append(R(20, 16, 802, 441, "#0f172a", rx=8))
    svg.append(T(38, 48, "XG3 周观察池 · 主板 50 只 · 最终复选 · 严格口径技术结构图集", 9.5, "#7dd3fc", weight="700"))
    svg.append(T(38, 88, "缠论 × 艾略特波浪 · 日K / 周K 深度分析", 29, "#ffffff", weight="700"))
    svg.append(T(38, 111, "严格缠论 V6.7（新笔/特征序列线段/严格中枢/三类买卖点）+ 波浪五项硬规则 + 均线揉搓；每只2页 · 16:9 横版矢量", 8.6, "#cbd5e1"))
    stats = [("50 只", "沪深主板 · 非ST · 非两融优先"), ("100 页", "图表页（封面另计）"),
             (iso(day), "数据截止收盘"), ("500日 / 300周", "分析窗口（展示180日/120周）")]
    for i, (big, cap) in enumerate(stats):
        x = 38 + i * 192
        svg.append(R(x, 127, 180, 50, "#1e293b", "#334155", 0.6, 4))
        svg.append(T(x + 12, 153, big, 19, "#f8fafc", weight="700"))
        svg.append(T(x + 12, 168, cap, 7.0, "#94a3b8"))
    # four panels
    fit = collections.Counter(r["fit_type"] for r in data)
    d_trend = collections.Counter(short_trend(r["daily"]["chan"]["trend"]) for r in data)
    w_trend = collections.Counter(short_trend(r["weekly"]["chan"]["trend"]) for r in data)
    margin_false = sum(1 for r in data if not r["margin"])
    panels = []
    panels.append(("日线严格缠论趋势", list(d_trend.most_common(4)), "#7dd3fc"))
    panels.append(("周线严格缠论趋势", list(w_trend.most_common(4)), "#7dd3fc"))
    panels.append(("复选类型与两融", [("A 日周双向上", fit.get("A 日周双向上", 0)), ("B 均线揉搓", fit.get("B 均线揉搓", 0)),
                                      ("A+B（两类均满足）", fit.get("A+B", 0)), ("非两融 / 两融", f"{margin_false} / {len(data)-margin_false}")], "#fbbf24"))
    panels.append(("边界与口径", [("流通市值最大", f"{max(r['circ_yi'] for r in data):.1f} 亿"), ("户数最大", f"{max(r['holders'] for r in data):,} 户"),
                                  ("日/周级别", "分别严格计算"), ("分钟级别", "本地无分钟线")], "#fbbf24"))
    for i, (title, items, col) in enumerate(panels):
        x = 38 + i * 192; y = 190
        svg.append(R(x, y, 180, 130, "#111c32", "#334155", 0.6, 4))
        svg.append(T(x + 10, y + 18, title, 8.2, "#bfdbfe", weight="700"))
        yy = y + 40
        for k, v in items:
            svg.append(T(x + 10, yy, str(k), 7.2, "#e2e8f0"))
            svg.append(T(x + 170, yy, str(v), 7.4, col, anchor="end", weight="700"))
            yy += 20
    notes = [
        f"范围：最终复选主板50只（按非两融优先→流通市值升序→代码升序；rank 1–{margin_false} 非两融、{margin_false+1}–50 两融）；每只2页：日K第2i页、周K第2i+1页。",
        "数据：本地库前复权日线；日线分析500根/展示180根，周线分析300周/展示120周。本地无分钟线，未做30/5分钟区间套与多级别递归；日/周分别严格计算。",
        "严格缠论：cjohnchen/chanlun-skill V6.7（commit 96c2238b0315）：分型→新笔→特征序列线段→严格中枢→力度背驰→一/二/三买卖点；一买需趋势前提，三买需回抽不触ZG且止跌。",
        "严格波浪：收盘ZigZag只作摆动切割；只认通过五项硬规则的推动浪（浪2不破浪1起点、浪3过浪1终点且非最短、浪4不重叠浪1、不全延长）与合规ABC。",
        "复选规则：A 日周双向上 或 B 日线均线揉搓（四线极差≤8%、近20日MA20±3%内≥10日、上下各≥3日、上下穿≥2次、MA20不降）；剔除最近180个交易日（日K展示窗口）出现连续≥2个涨停的股票；均满足≤300亿、≤10万户、非ST/主板/≥3元。",
        "说明：为规则化结构位次与假设，不是预测，不构成投资建议。",
    ]
    yy = 336.0
    for ln in notes:
        for wl in wrap(ln, 758, 6.9):
            svg.append(T(38, yy, wl, 6.9, "#cbd5e1"))
            yy += 11.2
    svg.append(T(38, 449, f"数据来源：本地行情库（只读）｜ 图表页 {total_pages-1} 页 + 封面 ｜ Python + Typst 矢量", 5.8, "#64748b"))
    svg.append(T(818, 464, "第 001/101 页", 6.2, "#64748b", anchor="end"))
    svg.append("</svg>")
    return "\n".join(svg)



def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def render(data, out, day, cutoff):
    codes = [x['code'] for x in data]
    title = f'{day}_主板50只_缠论波浪日K周K分析'
    folder = out/'build'
    folder.mkdir()
    errors=[]
    toc=[[1,'封面',1]]
    typ=['#set page(width:842pt,height:473pt,margin:0pt)','#set text(font:"Microsoft YaHei")',f'#set document(title:"{title}")']
    def page(n,svg):
        fn=f'p{n:03d}.svg'
        (folder/fn).write_text(svg,encoding='utf-8')
        typ.append(f'#page[#image("{fn}",width:842pt,height:473pt)]')
    cover=cover_page(data,101,day)
    page(1,cover)
    for i,x in enumerate(data,1):
        toc.append([1,f"{i:02d} {x['name']} {x['code']}",2*i])
        for j,(tf,lab) in enumerate([('daily','日K'),('weekly','周K')]):
            n=i*2+j
            svg=chart_page(x,tf,n,101,errors,day,cutoff)
            page(n,svg)
            toc.append([2,lab+'严格缠论波浪分析',n])
    check(not errors,str(errors))
    (folder/'atlas.typ').write_text('\n'.join(typ),encoding='utf-8')
    subprocess.run(['typst','compile','atlas.typ','raw.pdf'],cwd=folder,check=True)
    ready=folder/'verified.pdf'
    with pdf.open(folder/'raw.pdf') as doc:
        check(len(doc)==101,'页数异常')
        doc.set_toc(toc)
        doc.save(ready,garbage=4,deflate=True)
    with pdf.open(ready) as doc:
        check(len(doc)==101 and len(doc.get_toc())==151,'书签或页数异常')
        for n,pg in enumerate(doc,1):
            t=pg.get_text()
            check(iso(day) in t and pg.rect==pdf.Rect(0,0,842,473) and not pg.get_images() and pg.get_drawings(),f'第{n}页日期或图表异常')
            check(not re.search(r'\b(None|nan|NaN|null|undefined|Traceback)\b',t) and all(-.5<=w[0] and -.5<=w[1] and w[2]<=842.5 and w[3]<=473.5 for w in pg.get_text('words')),f'第{n}页文本异常')
            if n>1:
                i=n//2
                header=t[:150]
                check(all(v in header for v in (codes[i-1],data[i-1]['name'],f'{i:02d}/50','周K' if n%2 else '日K')),f'第{n}页映射异常')
            if n in (1,2,3,100,101):pg.get_pixmap().save(folder/f'{n}.png')

    ready.rename(out/(title+'.pdf'))
