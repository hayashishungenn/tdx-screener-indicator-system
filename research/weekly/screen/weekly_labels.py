
"""Input checks and non-ranking indicator labels for a completed weekly pool."""
from datetime import datetime, timedelta
from pathlib import Path
import sys

_WEEKLY_DIR = Path(__file__).resolve().parents[1]
if str(_WEEKLY_DIR) not in sys.path:
    sys.path.insert(0, str(_WEEKLY_DIR))

import pandas as pd

from market_calendar import is_known_closure, warn_known_closure


def require_week_end(con, asof, calendar=None):
    date = datetime.strptime(str(asof), "%Y%m%d").date()
    if date.weekday() > 4:
        raise ValueError("Expected a weekday market session")
    until_friday = 4 - date.weekday()
    days = [int((date + timedelta(days=i)).strftime("%Y%m%d")) for i in range(until_friday+1)]
    sessions = dict(con.execute(
        "SELECT date,is_trading FROM trading_calendar WHERE date BETWEEN ? AND ?", (asof, days[-1])
    ))
    for known_day in list(sessions):
        if is_known_closure(known_day):
            if sessions[known_day] == 1:
                warn_known_closure(known_day, "weekly_labels.require_week_end")
            sessions[known_day] = 0
    if sessions.get(asof) != 1:
        raise ValueError("The requested date is not a confirmed trading session")
    if calendar is not None:
        extra = pd.read_csv(calendar, dtype={"date": str}, encoding="utf-8-sig")
        if not {"date", "is_trading"}.issubset(extra.columns):
            raise ValueError("Calendar must include date,is_trading")
        dates = pd.to_datetime(extra.date.str.replace("-", "", regex=False), format="%Y%m%d")
        flags = pd.to_numeric(extra.is_trading, errors="raise")
        if dates.isna().any() or dates.duplicated().any() or not flags.isin([0, 1]).all():
            raise ValueError("Calendar dates must be unique and flags must be 0 or 1")
        for day, flag in zip(dates.dt.strftime("%Y%m%d").astype(int), flags.astype(int)):
            if day in days:
                if day in sessions and flag != sessions[day]:
                    raise ValueError("Supplemental calendar conflicts with the database")
                sessions[day] = flag
    if any(sessions.get(day) != 0 for day in days[1:]):
        raise ValueError("Week not complete: a later session exists or its closure is unverified")


def oscillator(bars):
    close = bars["c"]
    dif = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    dea = dif.ewm(span=9, adjust=False).mean()
    h9 = bars.h.rolling(9, min_periods=1).max()
    l9 = bars.l.rolling(9, min_periods=1).min()
    rsv = ((close-l9) / (h9-l9)).fillna(0.5) * 100
    def seeded(values):
        return (pd.concat([pd.Series([50.0]), values], ignore_index=True)
                .ewm(alpha=1/3, adjust=False).mean().iloc[1:].to_numpy())
    k = seeded(rsv)
    d = seeded(pd.Series(k))
    return pd.DataFrame({"gap": (dif-dea).to_numpy(), "k": k, "d": d}, index=bars.index)


def annotate_pool(ranked, prices, market_dates, asof):
    """Annotate only the already-ranked names, preserving membership and order."""
    selected = set(ranked.symbol)
    labels = {}
    market_dates = [d for d in market_dates if not is_known_closure(d)]
    cutoff = market_dates[-5] if len(market_dates) >= 5 else asof
    for symbol, g in prices[prices.symbol.isin(selected)].groupby("symbol"):
        g = g.loc[(g.date <= asof) & (g.volume_shares > 0), ["date", "h", "l", "c"]]
        g = g[(g[["h", "l", "c"]] > 0).all(axis=1)].sort_values("date")
        if len(g) < 35 or int(g.date.iloc[-1]) != asof:
            continue
        day = oscillator(g)
        kd = day.k - day.d
        mc = (day.gap > 0) & (day.gap.shift(1) <= 0)
        kc = (kd > 0) & (kd.shift(1) <= 0)
        dm = bool(mc[g.date >= cutoff].any())
        dk = bool(kc[g.date >= cutoff].any())
        label = dict(
            daily_macd_cross_5d=dm, daily_kdj_cross_5d=dk,
            daily_double_cross_5d=bool(dm and dk and day.gap.iloc[-1] > 0 and kd.iloc[-1] > 0),
        )
        week_id = pd.to_datetime(g.date.astype(str), format="%Y%m%d").dt.to_period("W-FRI")
        week = g.groupby(week_id).agg(date=("date", "last"), h=("h", "max"), l=("l", "min"), c=("c", "last"))
        if len(week) >= 35:
            w = oscillator(week)
            last = w.iloc[-1]
            change = float(last.gap - w.gap.iloc[-2])
            label.update(
                weekly_label_date=int(week.date.iloc[-1]),
                weekly_k=round(float(last.k), 4), weekly_d=round(float(last.d), 4),
                weekly_macd_gap=round(float(last.gap), 6), weekly_macd_gap_change=round(change, 6),
                weekly_strengthening=bool(last.k > last.d and change > 0),
            )
        labels[symbol] = label
    cols = ["daily_macd_cross_5d", "daily_kdj_cross_5d", "daily_double_cross_5d",
            "weekly_label_date", "weekly_k", "weekly_d", "weekly_macd_gap",
            "weekly_macd_gap_change", "weekly_strengthening"]
    result = ranked.copy()
    for col in cols:
        result[col] = [labels.get(symbol, {}).get(col) for symbol in result.symbol]
    result["weekly_label_date"] = pd.array(result["weekly_label_date"], dtype="Int64")
    return result
