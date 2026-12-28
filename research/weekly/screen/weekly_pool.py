"""Fixed weekly watchlists. Use a point-in-time database for historical scans."""
import argparse
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
import sys

_WEEKLY_DIR = Path(__file__).resolve().parents[1]
if str(_WEEKLY_DIR) not in sys.path:
    sys.path.insert(0, str(_WEEKLY_DIR))

import numpy as np
import pandas as pd

from adjustment import causal_adjust
from market_calendar import load_trading_days
from pit import known_financial_date, load_latest_share_capital, parse_f314_date
from weekly_labels import require_week_end, annotate_pool


def parse_args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--asof", type=int, help="YYYYMMDD; defaults to last available bar")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mode", choices=["weekly", "oversold", "strict", "twice"], default="weekly")
    p.add_argument("--margin", type=Path, help="weekly only: dated margin CSV (date,symbol or date,code)")
    p.add_argument("--board", choices=["main", "chinext"], default="main", help="weekly board; never mix boards")
    p.add_argument("--calendar", type=Path, help="optional complete date,is_trading calendar for holiday-shortened weeks")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--cap", type=float, default=None, help="float market cap ceiling in CNY 100m")
    p.add_argument("--holders", type=int, default=None)
    args = p.parse_args()
    if args.mode != "weekly" and (args.board != "main" or args.calendar):
        p.error("--board chinext and --calendar are only for weekly")
    if args.mode == "weekly" and args.limit != 50:
        p.error("weekly requires a fixed limit of 50")
    if args.mode == "weekly" and args.board == "main" and not args.margin:
        p.error("weekly main board requires a main-board margin snapshot")
    if args.cap is None: args.cap = 300 if args.mode=="weekly" else 150
    if args.holders is None: args.holders = 120000 if args.mode=="weekly" else 100000
    if min(args.limit, args.cap, args.holders) <= 0:
        p.error("limit, cap and holders must be positive")
    return args


def margin_snapshot(path, asof):
    src = pd.read_csv(path, dtype=str, encoding="utf-8-sig")
    day = src.date.str.strip().str[:10].str.replace("-", "", regex=False)
    day = pd.to_datetime(day, format="%Y%m%d").dt.strftime("%Y%m%d").astype(int)
    known = day[day <= asof]
    if known.empty:
        raise ValueError("No margin snapshot on or before the requested date")
    latest = int(known.max())
    data = src[day == latest]
    if "symbol" in data:
        symbols = data.symbol.str.lower().str.strip()
    else:
        codes = data.code.str.strip().str.zfill(6)
        exchanges = codes.str[0].map({"0":"sz","3":"sz","6":"sh","4":"bj","8":"bj","9":"bj"})
        symbols = exchanges + codes
    symbols = set(symbols[symbols.str.fullmatch(r"(?:sz|sh)\d{6}", na=False)])
    if not symbols:
        raise ValueError("No Shanghai/Shenzhen symbols found in margin snapshot")
    return latest, symbols


def weekly_rank(frame):
    if len(frame) < 50:
        raise ValueError(f"Only {len(frame)} eligible stocks after both fallback tiers")
    ranked = frame.sort_values(
        ["tier", "margin", "float_yuan", "total", "dist_high", "symbol"],
        ascending=[True, True, True, False, True, True],
    ).head(50).copy()
    if ranked.symbol.nunique() != 50:
        raise ValueError("Expected 50 distinct stocks")
    ranked.insert(0, "rank", range(1, 51))
    return ranked


def _adjusted_bars(g, events):
    """Return causal multiplicative adjusted OHLC (yuan) and raw references."""
    dates = [int(x) for x in g.date.to_numpy()]
    closes = g.c_raw.to_numpy(dtype=float) * 100.0
    highs = (g.h_raw.to_numpy(dtype=float) if "h_raw" in g else g.c_raw.to_numpy(dtype=float)) * 100.0
    lows = (g.l_raw.to_numpy(dtype=float) if "l_raw" in g else g.c_raw.to_numpy(dtype=float)) * 100.0
    opens = (g.o_raw.to_numpy(dtype=float) if "o_raw" in g else g.c_raw.to_numpy(dtype=float)) * 100.0
    adj = causal_adjust(dates, opens, highs, lows, closes, events)
    return {key: np.asarray(value, dtype=float) / 100.0 for key, value in adj.items()
            if key in ("open_adj", "high_adj", "low_adj", "close_adj")}


def continuous(g, events):
    # Causal multiplicative adjustment; apply each ex-date to the previous
    # traded close (cent-rounded reference) and carry through suspensions.
    adj = _adjusted_bars(g, events)
    return adj["close_adj"], adj["high_adj"]


def intraday_green(close_raw, open_raw):
    """Same-unit candle direction check (never mix adjusted and raw prices)."""
    return float(close_raw) > float(open_raw)


def oversold_score(c, o_raw, c_raw, volumes, mom, twice, rs, dev):
    """Pre-registered oversold/strict/twice score components.

    ``green`` must compare raw close with raw open (or adjusted close with
    adjusted open); mixing ``close_adj`` with ``open_raw`` inflates the score
    after splits/dividends.  Returns ``(points, turn, lift)``.
    """
    c = np.asarray(c, dtype=float)
    volumes = np.asarray(volumes, dtype=float)
    last = len(c) - 1
    green = intraday_green(c_raw[last], o_raw[last])
    turn = bool(green and c[last] > c[last - 4:last + 1].mean()
                and c[last - 1] <= c[last - 5:last].mean())
    lift = bool(green and c[last] > c[last - 1]
                and volumes[last] >= volumes[last - 4:last + 1].mean())
    points = (min(30, -2 * mom) + 10 * int(twice)
              + np.clip(45 - rs, 0, 25) + np.clip(-dev, 0, 15)
              + 10 * int(turn) + 10 * int(lift))
    return float(points), turn, lift


def quarter(date):
    return date // 10000 * 4 + (date // 100 % 100) // 3


def announcement_date(series):
    """财报公告日 f314（YYMMDD）转 YYYYMMDD；未知、0 与 991231 哨兵返回 NaN。"""
    return pd.Series([float(parsed) if parsed is not None else np.nan
                      for parsed in (parse_f314_date(v) for v in series)],
                     index=series.index, dtype=float)


def visible_financials(fin, asof, legacy):
    """按截止日实际可见口径筛选财报；legacy 模式要求 known 不晚于截止日，
    非 legacy 模式要求 known 严格早于截止日，之后调用方再取 tail(3)。"""
    fin = fin.sort_values(["symbol", "report_date"]).copy()
    fin = fin[fin.avail_date > 0].copy()
    if "f314" not in fin.columns:
        fin["f314"] = np.nan
    fin["ann"] = announcement_date(fin.f314)
    fin["known"] = [known_financial_date(avail, ann if pd.notna(ann) else None)
                    for avail, ann in zip(fin.avail_date, fin.ann)]
    fin = fin[fin.known.notna()].copy()
    if legacy:
        fin = fin[fin.known <= asof].copy()
    else:
        fin = fin[fin.known < asof].copy()
    return fin


def scan(con, args):
    ASOF = args.asof or con.execute("select max(date) from daily_prices").fetchone()[0]
    if not ASOF:
        raise ValueError("empty daily_prices")
    datetime.strptime(str(ASOF), "%Y%m%d")
    if not con.execute("select 1 from daily_prices where date=? limit 1", (ASOF,)).fetchone():
        raise ValueError("no daily prices for requested date")
    CIRC_MAX = args.cap * 1e8
    HOLDER_MAX = args.holders
    legacy = args.mode == "weekly"
    board = args.board
    if legacy:
        require_week_end(con, ASOF, args.calendar)
        margin_date, margin_codes = (None, None)
        if args.margin:
            margin_date, margin_codes = margin_snapshot(args.margin, ASOF)
            in_board = (lambda sym: sym.startswith(("sz300", "sz301"))) if board == "chinext" else (
                lambda sym: sym.startswith(("sh60", "sz00")))
            if not any(in_board(sym) for sym in margin_codes):
                raise ValueError(f"Margin snapshot has no {board} coverage")
            print("margin snapshot", margin_date, len(margin_codes))
        else:
            print("margin: unknown for all ChiNext stocks; not used for sorting")
    events = {}
    for sym, day, m, cash in con.execute(
        "select symbol,date,m_factor,c_amount from adjust_events where date<=? order by symbol,date,seq", (ASOF,)
    ):
        events.setdefault(sym, []).append((day, m, cash))
    uni = pd.read_sql_query("""
    SELECT s.symbol, s.code, s.name, s.board
    FROM stocks s
    WHERE s.active_status='active'
      AND ((?='main' AND s.board IN ('SH_MAIN','SZ_MAIN')) OR (?='chinext' AND s.board='CHINEXT'))
      AND s.name NOT LIKE '%ST%'
      AND s.name NOT LIKE '%退%'
    """, con, params=[board, board])
    print("universe", board, len(uni))

    trading_days = load_trading_days(con, end=ASOF, context="weekly_pool.scan")[-300:]
    dates = sorted(int(x) for x in trading_days)
    d0, d1 = dates[0], dates[-1]
    print("window", d0, d1, len(dates))

    lookup = uni.set_index('symbol')
    syms = uni["symbol"].tolist()

    def load_prices(syms, d0, d1, batch=500):
        out = []
        for i in range(0, len(syms), batch):
            b = syms[i:i+batch]
            ph = ",".join(["?"]*len(b))
            q = f"""SELECT symbol, date, open_raw/100.0 AS o_raw, high_raw/100.0 AS h_raw, low_raw/100.0 AS l_raw, close_raw/100.0 AS c_raw,
               amount_yuan, volume_shares FROM daily_prices WHERE date BETWEEN ? AND ? AND symbol IN ({ph})
               AND volume_shares>0 ORDER BY symbol,date"""
            out.append(pd.read_sql_query(q, con, params=[d0, d1]+b))
        return pd.concat(out, ignore_index=True)

    if not legacy:
        d0 = 20160101
    if not syms:
        raise ValueError(f"no eligible {board} stocks")
    px = load_prices(syms, d0, d1) if legacy else None


    cap_map = load_latest_share_capital(con, ASOF)
    cap = pd.DataFrame([
        dict(symbol=symbol, float_a_shares=row["float_a_shares"],
             total_shares=row["total_shares"], date=row["date"])
        for symbol, row in cap_map.items()
    ])
    if len(cap):
        cap = cap.set_index("symbol")
    else:
        cap = pd.DataFrame(columns=["float_a_shares", "total_shares", "date"]).set_axis([])
    print("cap symbols", len(cap))

    fin = pd.read_sql_query(f"SELECT symbol, report_date, avail_date, f242, f314 FROM financials WHERE avail_date<={ASOF} AND f242 IS NOT NULL AND f242>0", con)
    fin = dict(tuple(visible_financials(fin, ASOF, legacy).groupby("symbol")))

    def rsi_wilder(c, n=14):
        c = np.asarray(c, dtype=float)
        d = pd.Series(np.diff(c, prepend=c[0]))
        up = d.clip(lower=0); dn = -d.clip(upper=0)
        au = up.ewm(alpha=1/n, adjust=False).mean()
        ad = dn.ewm(alpha=1/n, adjust=False).mean()
        rs = au/ad
        return (100-100/(1+rs)).fillna(50).values

    rows = []
    def files():
        if legacy:
            yield from px.groupby("symbol")
        else:
            for i in range(0,len(syms),80):
                yield from load_prices(syms[i:i+80],d0,d1).groupby("symbol")

    for sym, g in files():
        if not legacy:
            g = g[g.volume_shares>0]
        if sym not in fin:
            continue
        f = fin[sym]
        if f.f242.iloc[-1] > HOLDER_MAX:
            continue
        if not legacy:
            if len(f)<2:
                continue
            ff = f.tail(3)
            valid = (ff.ann>ff.report_date)&(ff.ann<ASOF)
            q = quarter(ff.report_date)
            if not valid.tail(2).all() or q.iloc[-1]-q.iloc[-2]!=1 or ff.f242.iloc[-1]>=ff.f242.iloc[-2]:
                continue
            twice = bool(len(ff)==3 and valid.all() and q.iloc[-1]-q.iloc[0]==2 and ff.f242.iloc[0]>ff.f242.iloc[1])
            if args.mode=="twice" and not twice:
                continue
        g = g.sort_values("date").reset_index(drop=True)
        if len(g) < 260:
            continue
        if g["date"].iloc[-1] != ASOF:
            continue
        c_raw = g["c_raw"].values; h_raw = g["h_raw"].values; l_raw = g["l_raw"].values
        o_raw = g["o_raw"].values
        adj = _adjusted_bars(g, events.get(sym, []))
        c = adj["close_adj"]; h = adj["high_adj"]; l = adj["low_adj"]
        amt = g["amount_yuan"].values
        last = len(g)-1
        price = float(c_raw[last])
        adj_price = float(c[last])
        if legacy and (price<3 or g.volume_shares.iloc[-1]<=0): continue
        ma5 = pd.Series(c).rolling(5).mean().values
        ma10 = pd.Series(c).rolling(10).mean().values
        ma20 = pd.Series(c).rolling(20).mean().values
        ma60 = pd.Series(c).rolling(60).mean().values
        if np.isnan(ma20[last]) or np.isnan(ma60[last]):
            continue
        avg20_amt = float(np.mean(amt[last-19:last+1]))
        if avg20_amt < 50_000_000:
            continue
        win_h = h[last-249:last+1].max()
        dist_high = (c[last]/win_h-1)*100
        c20 = c[last-20]
        rise20 = (c[last]/c20-1)*100
        if legacy and rise20 > 20:
            continue
        rsi = rsi_wilder(c, 14)[last]
        if legacy and rsi > 75:
            continue
        if sym not in cap.index:
            continue
        flt = cap.loc[sym, "float_a_shares"]
        if not flt or flt <= 0:
            continue
        circ_mv = price * float(flt)
        if circ_mv > CIRC_MAX:
            continue
        vol_ratio = float(amt[last]/avg20_amt) if avg20_amt > 0 else 1.0
        dist_ma20 = (adj_price/float(ma20[last])-1)*100
        day_pct = (c[last]/c[last-1]-1)*100
        stale = (amt[last] >= 1.5*avg20_amt) and (day_pct < 3.0)
        up_shadow = (h[last-19:last+1]/c[last-19:last+1]-1)*100
        n_pullback = int(np.sum(up_shadow >= 4.0))
        if not legacy:
            dev = 100*(c[-1]/np.mean(c[-20:])-1)
            rs = float(rsi)
            if rs>35 and dev>-8:
                continue
            if args.mode=="strict" and (stale or n_pullback>=2):
                continue
            mom = 100*(f.f242.iloc[-1]/f.f242.iloc[-2]-1)
            points, turn, lift = oversold_score(
                c, o_raw, c_raw, g.volume_shares.values, mom, twice, rs, dev)
            rows.append(dict(symbol=sym, name=lookup.at[sym,"name"], total=points, dist_high=round(dist_high,1),
                             holder_mom=mom, twice=twice, rsi=rs, dist_ma20=dev, stale=stale, n_pullback=n_pullback))
            continue
        tier = 2 if stale or n_pullback >= 2 else int(dist_high > -25)
        m5, m10, m20, m60 = float(ma5[last]), float(ma10[last]), float(ma20[last]), float(ma60[last])
        forms = []
        spread = (max(m5,m10,m20)-min(m5,m10,m20))/min(m5,m10,m20)*100 if min(m5,m10,m20) > 0 else 99
        if spread <= 8:
            forms.append("均线粘合")
        recent_low = float(np.min(l[last-9:last+1]))
        if (abs(recent_low-m20)/m20*100 <= 3.0) and (adj_price >= m20*0.98) and (abs(dist_ma20) <= 15):
            forms.append("回踩20日线")
        m20_prior = float(ma20[last-1])
        if (m5>m10>m20) and (m20>m20_prior) and (adj_price>m60) and ((adj_price/m60-1)*100 <= 30):
            forms.append("老鸭头")
        tech = 0
        tech += 8 if adj_price > m20 else 3
        tech += 4 if m5 > m10 else 1
        tech += 3 if m10 > m20 else 0
        if -5 <= dist_ma20 <= 10:
            tech += 10
        elif -10 <= dist_ma20 <= 15:
            tech += 7
        elif dist_ma20 < -10:
            tech += 4
        else:
            tech += 2
        if 45 <= rsi <= 65:
            tech += 10
        elif 35 <= rsi < 45 or 65 < rsi <= 70:
            tech += 7
        else:
            tech += 4
        if 0.6 <= vol_ratio <= 1.5:
            tech += 5
        elif 0.3 <= vol_ratio < 0.6 or 1.5 < vol_ratio <= 2.5:
            tech += 3
        else:
            tech += 1
        tech = min(tech, 40)
        if dist_high <= -50:
            bot = 20
        elif dist_high <= -25:
            bot = int(np.floor(-dist_high*0.4+0.5))
        else:
            bot = 10
        if rise20 <= -10:
            bot += 10
        elif rise20 <= 0:
            bot += 7
        elif rise20 <= 10:
            bot += 5
        else:
            bot += 2
        bot = min(bot, 30)

        holder_score, mom, streak = 12, None, 0
        if len(f) >= 2:
            cur_h, prev_h = float(f["f242"].iloc[-1]), float(f["f242"].iloc[-2])
            mom = (cur_h/prev_h-1)*100 if prev_h > 0 else None
            vals = f["f242"].values
            streak = 0
            for k in range(len(vals)-1, 0, -1):
                if vals[k] < vals[k-1]:
                    streak += 1
                else:
                    break
            if mom is not None:
                if mom <= -10:
                    holder_score = 30
                elif mom <= -5:
                    holder_score = 26
                elif mom <= 0:
                    holder_score = 22
                elif mom <= 10:
                    holder_score = 16
                elif mom <= 25:
                    holder_score = 12
                else:
                    holder_score = 8
                if streak >= 2:
                    holder_score = min(30, holder_score+2)
        bonus = 0
        if "均线粘合" in forms:
            bonus += 5
        if "回踩20日线" in forms:
            bonus += 5
        if "老鸭头" in forms:
            bonus += 5
        bonus = min(bonus, 10)
        total = tech + bot + holder_score + bonus
        rows.append(dict(symbol=sym, code=lookup.loc[sym, "code"], name=lookup.loc[sym, "name"],
            price=round(adj_price, 2), ma20=round(float(ma20[last]), 2), dist_ma20=round(dist_ma20, 1), dist_high=dist_high,
            rise20=round(rise20, 1), rsi=round(float(rsi), 1), vol_ratio=round(vol_ratio, 2), avg20_yi=round(avg20_amt/1e8, 2),
            tier=tier, supplement=tier > 0, stale=stale, margin_date=margin_date, margin=(sym in margin_codes if margin_codes is not None else None),
            float_yuan=circ_mv, circ_yi=round(circ_mv/1e8, 1), tech=tech, bottom=bot, holder=holder_score, bonus=bonus, total=total,
            holder_mom=round(mom, 1) if mom is not None else None, streak=streak,
            holder_last=(float(f['f242'].iloc[-1]) if len(f) >= 1 else None), forms="/".join(forms),
            prefer=bool(tier==0 and mom is not None and mom<0 and -5<=dist_ma20<=2 and ("均线粘合" in forms or "回踩20日线" in forms)), rankkey=total+min(1,-dist_high/100)*0.5, low_raw=round(float(l_raw[last]), 2), day_pct=round(day_pct, 1), n_pullback=n_pullback))


    if legacy:
        result = weekly_rank(pd.DataFrame(rows).assign(date=ASOF, board=board))
        adj_px = px[px.symbol.isin(set(result.symbol))].copy()
        for sym, g in adj_px.groupby("symbol"):
            ordered = g.sort_values("date")
            adj = _adjusted_bars(ordered, events.get(sym, []))
            adj_px.loc[ordered.index, "h"] = adj["high_adj"]
            adj_px.loc[ordered.index, "l"] = adj["low_adj"]
            adj_px.loc[ordered.index, "c"] = adj["close_adj"]
        return annotate_pool(result, adj_px, dates, ASOF)
    if not rows:
        return pd.DataFrame(columns=["date", "symbol", "name", "total", "dist_high"])
    df = pd.DataFrame(rows)
    df.insert(0,"date",ASOF)
    return df.sort_values(["total", "dist_high", "symbol"], ascending=[False, True, True]).head(args.limit)


if __name__ == "__main__":
    args = parse_args()
    with closing(sqlite3.connect(args.db.resolve().as_uri()+"?mode=ro", uri=True)) as con:
        con.execute("pragma query_only=on")
        selected = scan(con, args)
    selected.to_csv(args.out, index=False, encoding="utf-8", mode="x")
    print(f"{args.mode}: {len(selected)}")
