"""Legacy weekly factor research builder (module-safe R1 revision).

The original script opened the database and wrote ``calendar.csv`` at import
time.  R1 moves all I/O into :func:`run` / :func:`main` while keeping the
legacy CLI contract (``python factors.py <db>`` writes ``calendar.csv`` and
``features.csv.gz`` into the current directory).

PIT financial visibility follows the causal rule used by ``risk_filter.py``:
filter to ``known < signal_date`` first, then rank by ``report_date``
descending to obtain the latest and two prior periods.  This prevents a
delayed older annual report from overriding a newer quarterly report.
"""
from pathlib import Path
import sqlite3
import sys

import numpy as np
import pandas as pd

from adjustment import causal_adjust
from pit import (known_financial_date, load_share_capital_series,
                 parse_f314_date)


def shift(x, n=1):
    x = np.asarray(x)
    if n <= 0:
        return x.copy() if n == 0 else np.r_[x[-n:], np.full(-n, np.nan)][:len(x)]
    out = np.full(x.shape, np.nan, dtype=float)
    if n < len(x):
        out[n:] = x[:-n]
    return out


def roll(x, n, k='mean'):
    return getattr(pd.Series(x).rolling(n), k)().to_numpy()


def sma(x, a):
    return pd.Series(x).ewm(alpha=a, adjust=False).mean().to_numpy()


def cross(a, b):
    return (a > b) & (shift(a) <= shift(b))


def filt(x):
    y = x.copy()
    for j in np.flatnonzero(x):
        if y[j]:
            y[j + 1:j + 6] = False
    return y


def _pit_top3(fin_rows, dates):
    """Causal top-three financial records by report_date for each date.

    ``fin_rows`` contains dictionaries with ``known``, ``report_date``,
    ``avail_date``, ``f242``, ``f239`` and ``f264``.  Only records with
    ``known < date`` are visible.  Returns arrays ``gd, g1, g2, flt, top,
    avail, report, prior`` aligned to ``dates``.
    """
    n = len(dates)
    gd = np.zeros(n, dtype=float)
    g1 = np.zeros(n, dtype=float)
    g2 = np.zeros(n, dtype=float)
    flt = np.zeros(n, dtype=float)
    top = np.zeros(n, dtype=float)
    avail = np.zeros(n, dtype=float)
    report = np.zeros(n, dtype=float)
    prior = np.zeros(n, dtype=float)
    if not fin_rows:
        return gd, g1, g2, flt, top, avail, report, prior
    records = sorted(fin_rows, key=lambda r: (r["known"], r["report_date"]))
    active = {}
    pointer = 0
    for i, day in enumerate(dates):
        while pointer < len(records) and records[pointer]["known"] < int(day):
            rec = records[pointer]
            previous = active.get(rec["report_date"])
            if previous is None or rec["known"] >= previous["known"]:
                active[rec["report_date"]] = rec
            pointer += 1
        if not active:
            continue
        top3 = sorted(active.values(), key=lambda r: (r["report_date"], r["known"]),
                      reverse=True)[:3]
        latest = top3[0]
        gd[i] = latest["f242"]
        g1[i] = top3[1]["f242"] if len(top3) > 1 else 0.0
        g2[i] = top3[2]["f242"] if len(top3) > 2 else 0.0
        flt[i] = latest["f239"]
        top[i] = latest["f264"]
        avail[i] = latest["avail_date"]
        report[i] = latest["report_date"]
        prior[i] = top3[1]["report_date"] if len(top3) > 1 else latest["report_date"]
    return gd, g1, g2, flt, top, avail, report, prior


def calc(con, cal, ends, sym, board, name=''):
    bars = np.array(con.execute(
        """select date,open_raw,high_raw,low_raw,close_raw,amount_yuan,volume_shares
           from daily_prices where symbol=? and date>=20160101 and volume_shares>0
           order by date""", (sym,)).fetchall(), float)
    if len(bars) < 61:
        return None
    dt, o, h, l, c, a, v = bars.T
    d = dt.astype(int)
    n = len(c)
    ii = np.arange(n)
    pos = cal.searchsorted(d)
    ev_rows = con.execute(
        'select date,m_factor,c_amount from adjust_events where symbol=? and date>? order by date, seq',
        (sym, int(d[0]))).fetchall()
    adj = causal_adjust(d, o, h, l, c, ev_rows)
    prev = np.asarray(adj['ref_raw'], dtype=float)
    if np.any(prev <= 0):
        raise ValueError(sym)
    C = np.asarray(adj['close_adj']) / 100
    H = np.asarray(adj['high_adj']) / 100
    L = np.asarray(adj['low_adj']) / 100
    O = np.asarray(adj['open_adj']) / 100

    cap_rows = load_share_capital_series(con, int(d[-1])).get(sym, [])
    if not cap_rows:
        return None
    cap_dates = np.array([r["date"] for r in cap_rows], dtype=float)
    cap_shares = np.array([r["float_a_shares"] for r in cap_rows], dtype=float)
    mv = np.r_[0.0, cap_shares][cap_dates.searchsorted(d, 'right')] * c / 1e10

    fin_raw = np.array(con.execute(
        """select avail_date,f242,f239,f264,report_date,f314 from financials
           where symbol=? and avail_date>0 and f242>0 order by avail_date,report_date""",
        (sym,)).fetchall(), float)
    if not len(fin_raw):
        return None
    fin_rows = []
    for avail_date, f242, f239, f264, report_date, f314 in fin_raw:
        ann = parse_f314_date(f314, report_date)
        known = known_financial_date(avail_date, ann)
        if known is None:
            continue
        fin_rows.append(dict(known=known, report_date=int(report_date),
                             avail_date=int(avail_date), f242=f242,
                             f239=f239, f264=f264))
    if not fin_rows:
        return None
    gd, g1, g2, flt, top, avail, report, prior = _pit_top3(fin_rows, d)

    ok = (ii >= 59) & (d >= 20180101) & (mv > 0) & (mv <= 500) & ~(gd > 150000)
    if not ok.any():
        return None
    M = lambda t: roll(C, t)
    m3, m5, m6, m10, m12, m13, m20, m24, m32, m60 = map(M, [3, 5, 6, 10, 12, 13, 20, 24, 32, 60])
    ch = np.diff(C, prepend=C[0])
    mov = sma(abs(ch), 1 / 14)
    rsi = np.where(mov > 0, 100 * sma(ch.clip(0), 1 / 14) / np.maximum(mov, 1e-6), 50)
    bavg = (C / m6 + C / m24 + C / m32) / 3 - 1
    devadj = C / m20 - 1
    repair = cross(roll(C / m13 - 1, 3), np.zeros(n)) & (roll(roll(C / M(34) - 1, 3) < -.15, 8, 'sum') > 1)
    start = (roll(bavg <= -.20, 10, 'max') > 0) & cross(m3, m5) & (C < m60)
    turn = cross(C, m5) & (C > O)
    lift = (C > shift(C)) & (C > O) & (v >= roll(v, 5))
    avg = roll(a, 20)
    vr = a / np.maximum(avg, 1)
    dist = C / roll(H, 250, 'max') - 1
    r = C / np.maximum(shift(C, 20), .0001) - 1
    dev = C / m20 - 1
    gate = (ok & board.endswith('MAIN') & (ii >= 259) & (gd > 0) & (avg >= 5e7)
            & (dist <= -.25) & (r <= .2) & (rsi <= 75)
            & ~((vr >= 1.5) & (C < 1.03 * shift(C)))
            & (roll(H / C >= 1.04, 20, 'sum') < 2))
    base = ok & (mv <= 150) & (gd > 0) & (gd <= 100000) & (ii >= 259) & (avg >= 5e7)
    ids = np.flatnonzero(base & np.isin(d, ends)
                         & ((dist <= -.25) | (rsi <= 35) | (devadj <= -.08) | (bavg <= -.10)))
    if not len(ids):
        return None
    between = lambda x, u, w: (x >= u) & (x <= w)
    tech = (np.where(C > m20, 8, 3) + np.where(m5 > m10, 4, 1) + 3 * (m10 > m20)
            + np.select([between(dev, -.05, .1), between(dev, -.1, .15), dev < -.1], [10, 7, 4], 2)
            + np.select([between(rsi, 45, 65), between(rsi, 35, 70)], [10, 7], 4)
            + np.select([between(vr, .6, 1.5), between(vr, .3, 2.5)], [5, 3], 1))
    bot = np.floor(np.clip(-40 * dist, 10, 20)) + np.select([r <= -.1, r <= 0, r <= .1], [10, 7, 5], 2)
    gr = gd / np.maximum(g1, 1) - 1
    valid = (gd > 0) & (g1 > 0)
    gp = np.where(valid, np.minimum(30, np.select(
        [gr <= t for t in [-.1, -.05, 0, .1, .25]], [30, 26, 22, 16, 12], 8)
        + 2 * ((gd < g1) & (g1 < g2))), 12)
    st = np.maximum.reduce([m5, m10, m20]) <= 1.08 * np.minimum.reduce([m5, m10, m20])
    pb = between(roll(L, 10, 'min'), .97 * m20, 1.03 * m20) & (C >= .98 * m20) & (abs(dev) <= .15)
    duck = (m5 > m10) & (m10 > m20) & (m20 > shift(m20, 5)) & (C > m60) & (C <= 1.3 * m60)
    score = tech + bot + gp + np.minimum(10, 5 * st + 5 * pb + 5 * duck)
    prefer = gate & between(dev, -.05, .02) & valid & (gr < 0) & (st | pb)
    out = dict(date=d, gate=gate, score=score, dist=dist, prefer=prefer, mv=mv, gd=gd, gp=gp,
               g1=g1, g2=g2, gr=gr, report=report, prior=prior, avail=avail, tech=tech, bot=bot,
               bonus=score - tech - bot - gp, rsi=rsi, dev=devadj, bavg=bavg, r=r, vr=vr,
               st=st, pb=pb, duck=duck, price=c / 100,
               stall=(vr >= 1.5) & (C < 1.03 * shift(C)),
               fade=roll(H / C >= 1.04, 20, "sum") >= 2, turn=turn, lift=lift)
    lim = np.where((board == 'STAR') | ((board == 'CHINEXT') & (d >= 20200824)), .2, .1)
    is_st = ('ST' in str(name).upper()) or ('退' in str(name))
    if is_st:
        lim = np.where(~((board == 'STAR') | ((board == 'CHINEXT') & (d >= 20200824))), .05, lim)
    buy = ids + 1
    ix = buy.clip(max=n - 1)
    good = (buy < n) & (pos[ix] == pos[ids] + 1) & (o[ix] < np.floor(prev[ix] * (1 + lim[ix]) + .5))
    sell = np.minimum.accumulate(np.where(o > np.floor(prev * (1 - lim) + .5), ii, n)[::-1])[::-1]
    df = pd.DataFrame({k: x[ids] for k, x in out.items()})
    df['symbol'] = sym
    df['entry'] = np.where(good, d[ix], 0)
    for t in (5, 20):
        ex = np.r_[sell, n][d.searchsorted(cal[(pos[ids] + 1 + t).clip(max=len(cal) - 1)])]
        done = good & (ex < n) & (pos[ids] + 1 + t < len(cal))
        ex = ex.clip(max=n - 1)
        df[f'exit{t}'] = np.where(done, d[ex], 0)
        df[f'r{t}'] = np.where(done, O[ex] / O[ix] - 1 - .003, np.nan)
    for key, signal in dict(repair=repair, start=start, turn=turn, lift=lift).items():
        nextbar = np.minimum.accumulate(np.where(signal, ii, n)[::-1])[::-1]
        j = np.r_[nextbar, n][ids + 1]
        keep = (j < n) & (pos[j.clip(max=n - 1)] <= pos[ids] + 20)
        df[key + 'date'] = np.where(keep, d[j.clip(max=n - 1)], 0)
        ix = (j + 1).clip(max=n - 1)
        entered = keep & (j + 1 < n) & (pos[ix] == pos[j.clip(max=n - 1)] + 1) & (o[ix] < np.floor(prev[ix] * (1 + lim[ix]) + .5))
        ex = np.r_[sell, n][np.minimum(n, pos.searchsorted(pos[ix] + 20))]
        done = entered & (ex < n)
        ex = ex.clip(max=n - 1)
        df[key + 'exit'] = np.where(done, d[ex], 0)
        df[key + 'ret'] = np.where(done, O[ex] / O[ix] - 1 - .003, np.nan)
    return df


def load_calendar(con):
    idx = pd.read_sql(
        "select date,open_raw,close_raw from index_daily where symbol='sh000300' "
        "and date>=20160101 order by date", con)
    return idx


def run(db_path, out_dir='.'):
    db_path = Path(db_path)
    out_dir = Path(out_dir)
    db = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    db.execute('pragma query_only=1')
    try:
        idx = load_calendar(db)
        cal = idx.date.to_numpy()
        print(cal[[0, -1]], flush=True)
        idx.to_csv(out_dir / 'calendar.csv', index=False)
        week = pd.to_datetime(cal.astype(str)).to_period('W-FRI')
        ends = cal[~week.duplicated(keep='last')]
        pool = []
        for i, (sym, board, name) in enumerate(db.execute(
                "select symbol,board,name from stocks where board in ('SH_MAIN','SZ_MAIN') order by symbol").fetchall()):
            if i % 500 == 0:
                print(i, flush=True)
            x = calc(db, cal, ends, sym, board, name or '')
            if x is not None:
                pool.append(x)
    finally:
        db.close()
    z = pd.concat(pool, ignore_index=True)
    z['tie'] = z.dist.round(3)
    z = z.sort_values(['date', 'score', 'tie', 'symbol'], ascending=[True, False, True, True])
    z.to_csv(out_dir / 'features.csv.gz', index=False,
             compression=dict(method='gzip', compresslevel=1))
    print(len(z), z.date.max())
    return z


def main(argv=None):
    argv = sys.argv if argv is None else argv
    if len(argv) < 2:
        raise SystemExit("usage: factors.py <readonly-db-path>")
    run(argv[1], '.')


if __name__ == '__main__':
    main()
