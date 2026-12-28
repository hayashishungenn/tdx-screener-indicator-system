"""Read-only data loading and point-in-time arrays (v2.5.0-R6)."""
from pathlib import Path
import sqlite3
import sys

import numpy as np

from .config import REPO_ROOT
from .rules import (build_rule_registry, fee_rule, limit_pct_array as
                    rules_limit_pct_array, limit_policy)

_WEEKLY_DIR = REPO_ROOT / "research" / "weekly"
if str(_WEEKLY_DIR) not in sys.path:
    sys.path.insert(0, str(_WEEKLY_DIR))

from adjustment import causal_adjust  # noqa: E402
from market_calendar import load_trading_days  # noqa: E402
from pit import (known_financial_date, load_share_capital_series,  # noqa: E402
                 parse_f314_date)


def connect_ro(path):
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    flag = con.execute("PRAGMA query_only").fetchone()
    if not flag or int(flag[0]) != 1:
        con.close()
        raise sqlite3.OperationalError("PRAGMA query_only=ON did not take effect")
    return con


def load_calendar(con, start=20140101, end=20261225):
    return load_trading_days(con, start=start, end=end, context="backtest.calendar")


def load_index_close(con, symbol="sh000300", start=20140101, end=20261225):
    rows = con.execute(
        "SELECT date,close_raw FROM index_daily WHERE symbol=? AND date BETWEEN ? AND ? ORDER BY date",
        (symbol, int(start), int(end))).fetchall()
    return {int(d): float(c) / 100.0 for d, c in rows if c and c > 0}


def load_index_bars(con, symbol="sh000300", start=20140101, end=20261225):
    """Load raw index OHLC in yuan for holding-period-aligned benchmarks."""
    rows = con.execute(
        """SELECT date,open_raw,high_raw,low_raw,close_raw,volume_lots
           FROM index_daily WHERE symbol=? AND date BETWEEN ? AND ? ORDER BY date""",
        (symbol, int(start), int(end))).fetchall()
    out = {}
    for d, o, h, l, c, vol in rows:
        if not c or c <= 0:
            continue
        out[int(d)] = dict(open=float(o) / 100.0 if o else None,
                           high=float(h) / 100.0 if h else None,
                           low=float(l) / 100.0 if l else None,
                           close=float(c) / 100.0,
                           volume=float(vol) if vol is not None else 0.0)
    return out


def load_stock_meta(con):
    rows = con.execute(
        """SELECT symbol,code,name,board,active_status,market FROM stocks
           WHERE active_status != 'new_no_bars' ORDER BY symbol""").fetchall()
    out = []
    for symbol, code, name, board, status, market in rows:
        name = name or ""
        out.append(dict(
            symbol=str(symbol), code=str(code or ""), name=name,
            board=str(board or ""), active_status=str(status or ""),
            market=str(market or ""),
            is_st_current=("ST" in name.upper()) or ("退" in name),
            is_main=board in ("SH_MAIN", "SZ_MAIN"),
            is_legacy_board=board in ("SH_MAIN", "SZ_MAIN", "CHINEXT", "STAR"),
            # R3-FIX-2: scan BSE too so the price-only delisted sensitivity
            # bound covers all 341 delisted names; other variants keep their
            # original not-BJ / mainboard gates.
            is_scannable_board=board in ("SH_MAIN", "SZ_MAIN", "CHINEXT", "STAR", "BSE"),
            is_active=status == "active",
        ))
    return out


def load_financials(con, asof=20261225):
    """Return symbol -> list of PIT records with ``known`` visibility date."""
    rows = con.execute(
        """SELECT symbol,report_date,avail_date,f314,f242,f239,f264 FROM financials
           WHERE avail_date>0 AND report_date<=? ORDER BY symbol,report_date""",
        (int(asof),)).fetchall()
    out = {}
    for symbol, report_date, avail_date, f314, f242, f239, f264 in rows:
        report_date = int(report_date)
        ann = parse_f314_date(f314, report_date)
        known = known_financial_date(avail_date, ann)
        if known is None:
            continue
        out.setdefault(str(symbol), []).append(dict(
            report_date=report_date,
            avail_date=int(avail_date),
            known=int(known),
            f242=float(f242) if f242 is not None else np.nan,
            f239=float(f239) if f239 is not None else np.nan,
            f264=float(f264) if f264 is not None else np.nan,
        ))
    return out


def pit_fin_arrays(dates, records):
    """Latest visible report by report_date for each date (known <= date)."""
    n = len(dates)
    holders = np.zeros(n, dtype=np.float64)
    f239 = np.zeros(n, dtype=np.float64)
    f264 = np.zeros(n, dtype=np.float64)
    report_date = np.zeros(n, dtype=np.int64)
    has_holder = np.zeros(n, dtype=bool)
    if not records:
        return dict(holders=holders, f239=f239, f264=f264,
                    report_date=report_date, has_holder=has_holder)
    recs = sorted(records, key=lambda r: (r["known"], r["report_date"]))
    active = {}
    pointer = 0
    for i, day in enumerate(dates):
        day = int(day)
        changed = False
        while pointer < len(recs) and recs[pointer]["known"] <= day:
            rec = recs[pointer]
            previous = active.get(rec["report_date"])
            if previous is None or rec["known"] >= previous["known"]:
                active[rec["report_date"]] = rec
                changed = True
            pointer += 1
        if not active:
            continue
        if i == 0 or changed or report_date[i - 1] == 0:
            latest = max(active.values(), key=lambda r: (r["report_date"], r["known"]))
        else:
            latest = active[max(active)]
        report_date[i] = latest["report_date"]
        h = latest["f242"]
        if np.isfinite(h) and h > 0:
            holders[i] = h
            has_holder[i] = True
        f239[i] = latest["f239"] if np.isfinite(latest["f239"]) and latest["f239"] > 0 else 0.0
        f264[i] = latest["f264"] if np.isfinite(latest["f264"]) and latest["f264"] > 0 else 0.0
    return dict(holders=holders, f239=f239, f264=f264,
                report_date=report_date, has_holder=has_holder)


def cap_arrays(dates, cap_rows):
    if not cap_rows:
        return np.full(len(dates), np.nan, dtype=np.float64)
    cap_dates = np.array([r["date"] for r in cap_rows], dtype=np.int64)
    shares = np.array([np.nan if (r.get("float_a_shares") is None
                                 or r.get("status") == "unknown")
                       else float(r["float_a_shares"]) for r in cap_rows], dtype=np.float64)
    idx = np.searchsorted(cap_dates, np.asarray(dates, dtype=np.int64), side="right") - 1
    out = np.full(len(dates), np.nan, dtype=np.float64)
    ok = idx >= 0
    out[ok] = shares[idx[ok]]
    return out


def limit_pct_array(dates, board, known_st_dates=None, mode="optimistic"):
    """Daily price-limit percentage from the dated rule registry.

    R5: historical daily ST status is absent from the local database and is
    always ``unknown``; current names are NEVER backfilled.  Effective limits
    are bounded via the rule registry (optimistic=upper, conservative=lower)
    and uses the rule segment's risk-warning rate only on dates explicitly
    supplied in ``known_st_dates`` (an explicit PIT set, never derived from
    current names; 5% or 10%/20% depending on the dated segment).
    """
    return rules_limit_pct_array(dates, board, known_st_dates=known_st_dates, mode=mode)


class ExecData:
    """Lightweight execution-only view (drops unused PIT/volume arrays)."""
    __slots__ = ("symbol", "code", "name", "board", "active_status", "is_st_current",
                 "is_main", "is_legacy_board", "is_active", "dates", "open_adj",
                 "high_adj", "close_adj", "open_raw", "high_raw", "low_raw",
                 "close_raw", "ref_raw", "limit_pct", "limit_pct_conservative",
                 "scale", "ca_events", "adjust_events", "start_date", "amount")

    def __init__(self, sd, mask):
        self.symbol = sd.symbol
        self.code = sd.code
        self.name = sd.name
        self.board = sd.board
        self.active_status = sd.active_status
        self.is_st_current = sd.is_st_current
        self.is_main = sd.is_main
        self.is_legacy_board = sd.is_legacy_board
        self.is_active = sd.is_active
        self.dates = sd.dates[mask]
        self.open_adj = sd.open_adj[mask]
        self.high_adj = sd.high_adj[mask]
        self.close_adj = sd.close_adj[mask]
        self.open_raw = sd.open_raw[mask]
        self.high_raw = sd.high_raw[mask]
        self.low_raw = sd.low_raw[mask]
        self.close_raw = sd.close_raw[mask]
        self.ref_raw = sd.ref_raw[mask]
        self.limit_pct = sd.limit_pct[mask]
        self.limit_pct_conservative = getattr(sd, "limit_pct_conservative", sd.limit_pct)[mask]
        self.scale = getattr(sd, "scale", np.ones(len(sd.dates), dtype=np.float64))[mask]
        src_events = getattr(sd, "ca_events", {}) or {}
        old_indices = np.flatnonzero(mask)
        events = {}
        for old_idx in old_indices:
            ev = src_events.get(int(old_idx))
            if ev:
                events[int(np.searchsorted(old_indices, old_idx))] = ev
        self.ca_events = events
        self.adjust_events = list(getattr(sd, "adjust_events", ()) or ())
        self.amount = sd.amount[mask]
        self.start_date = int(self.dates[0]) if len(self.dates) else 0

    def index(self, day):
        pos = int(np.searchsorted(self.dates, int(day)))
        if pos < len(self.dates) and int(self.dates[pos]) == int(day):
            return pos
        return -1

    def last_index_before_or_on(self, day):
        return int(np.searchsorted(self.dates, int(day), side="right")) - 1


class StockData:
    __slots__ = ("symbol", "code", "name", "board", "active_status", "is_st_current",
                 "is_main", "is_legacy_board", "is_active", "dates", "open_adj",
                 "high_adj", "low_adj", "close_adj", "open_raw", "high_raw", "low_raw",
                 "close_raw", "ref_raw", "amount", "volume", "float_shares", "holders",
                 "f239", "f264", "has_holder", "fin_report_date", "limit_pct",
                 "limit_pct_conservative", "scale", "ca_events", "adjust_events",
                 "start_date")

    def __init__(self, meta, dates, adj, raw, amount, volume, float_shares, fin, limit_pct,
                 limit_pct_conservative=None, scale=None, ca_events=None,
                 adjust_events=None):
        self.symbol = meta["symbol"]
        self.code = meta["code"]
        self.name = meta["name"]
        self.board = meta["board"]
        self.active_status = meta["active_status"]
        self.is_st_current = meta["is_st_current"]
        self.is_main = meta["is_main"]
        self.is_legacy_board = meta["is_legacy_board"]
        self.is_active = meta["is_active"]
        self.dates = np.asarray(dates, dtype=np.int32)
        self.open_adj = np.asarray(adj["open_adj"], dtype=np.float64) / 100.0
        self.high_adj = np.asarray(adj["high_adj"], dtype=np.float64) / 100.0
        self.low_adj = np.asarray(adj["low_adj"], dtype=np.float64) / 100.0
        self.close_adj = np.asarray(adj["close_adj"], dtype=np.float64) / 100.0
        self.open_raw = np.asarray(raw[:, 0], dtype=np.int32)
        self.high_raw = np.asarray(raw[:, 1], dtype=np.int32)
        self.low_raw = np.asarray(raw[:, 2], dtype=np.int32)
        self.close_raw = np.asarray(raw[:, 3], dtype=np.int32)
        self.ref_raw = np.asarray(adj["ref_raw"], dtype=np.int32)
        self.amount = np.asarray(amount, dtype=np.float64)
        self.volume = np.asarray(volume, dtype=np.float64)
        self.float_shares = np.asarray(float_shares, dtype=np.float64)
        self.holders = np.asarray(fin["holders"], dtype=np.float64)
        self.f239 = np.asarray(fin["f239"], dtype=np.float64)
        self.f264 = np.asarray(fin["f264"], dtype=np.float64)
        self.has_holder = np.asarray(fin["has_holder"], dtype=bool)
        self.fin_report_date = np.asarray(fin["report_date"], dtype=np.int32)
        self.limit_pct = np.asarray(limit_pct, dtype=np.float32)
        self.limit_pct_conservative = (np.asarray(limit_pct_conservative, dtype=np.float32)
                                       if limit_pct_conservative is not None
                                       else self.limit_pct)
        if scale is not None:
            self.scale = np.asarray(scale, dtype=np.float64)
        else:
            adj_open = np.asarray(adj["open_adj"], dtype=np.float64)
            raw_open = np.asarray(raw[:, 0], dtype=np.float64)
            self.scale = np.where(raw_open > 0, adj_open / raw_open, 1.0)
        self.ca_events = dict(ca_events or {})
        self.adjust_events = list(adjust_events or [])
        self.start_date = int(self.dates[0]) if len(self.dates) else 0

    def index(self, day):
        pos = int(np.searchsorted(self.dates, int(day)))
        if pos < len(self.dates) and int(self.dates[pos]) == int(day):
            return pos
        return -1

    def last_index_before_or_on(self, day):
        return int(np.searchsorted(self.dates, int(day), side="right")) - 1

    def to_exec(self, min_date=20151201):
        mask = self.dates >= int(min_date)
        if not mask.any():
            return self
        return ExecData(self, mask)


def load_stock_data(con, meta, start=20140101, end=20261225, cap_series=None, fin_map=None,
                    known_st_dates=None, skip_stats=None):
    """Load one stock's bars and PIT arrays.

    ``skip_stats`` (optional dict) accumulates aggregate skip counters by
    reason without recording stock codes, so ``coverage.json`` can disclose
    dropped symbols caused by non-positive raw OHLC or adjustment anomalies.
    """
    symbol = meta["symbol"]
    rows = con.execute(
        """SELECT date,open_raw,high_raw,low_raw,close_raw,amount_yuan,volume_shares
           FROM daily_prices WHERE symbol=? AND date BETWEEN ? AND ? AND volume_shares>0
           ORDER BY date""", (symbol, int(start), int(end))).fetchall()
    if len(rows) < 2:
        return None
    arr = np.asarray(rows, dtype=np.float64)
    dates = arr[:, 0].astype(np.int64)
    raw = arr[:, 1:5].astype(np.int64)
    if np.any(raw[:, 3] <= 0) or np.any(raw[:, 0] <= 0):
        if skip_stats is not None:
            skip_stats["invalid_nonpositive_ohlc"] = skip_stats.get("invalid_nonpositive_ohlc", 0) + 1
        return None
    if np.any(raw[:, 1] <= 0) or np.any(raw[:, 2] <= 0):
        if skip_stats is not None:
            skip_stats["invalid_nonpositive_ohlc"] = skip_stats.get("invalid_nonpositive_ohlc", 0) + 1
        return None
    amount = arr[:, 5]
    volume = arr[:, 6]
    events = con.execute(
        """SELECT date,m_factor,c_amount FROM adjust_events
           WHERE symbol=? AND date>? AND date<=? ORDER BY date,seq""",
        (symbol, int(dates[0]), int(end))).fetchall()
    try:
        adj = causal_adjust(dates, raw[:, 0], raw[:, 1], raw[:, 2], raw[:, 3], events)
    except ValueError:
        if skip_stats is not None:
            skip_stats["adjust_anomaly"] = skip_stats.get("adjust_anomaly", 0) + 1
        return None
    caps = cap_arrays(dates, (cap_series or {}).get(symbol, []))
    fin = pit_fin_arrays(dates, (fin_map or {}).get(symbol, []))
    lim = limit_pct_array(dates, meta["board"], known_st_dates, "optimistic")
    lim_cons = limit_pct_array(dates, meta["board"], known_st_dates, "conservative")
    ca_events = {}
    adjust_events = []
    for ev_date, factor, cash in events:
        if factor is None or float(factor) <= 0:
            continue
        adjust_events.append((int(ev_date), float(factor), float(cash or 0.0)))
        j = int(np.searchsorted(dates, int(ev_date), side="left"))
        if 0 < j < len(dates):
            ca_events.setdefault(j, []).append((float(factor), float(cash or 0.0)))
    return StockData(meta, dates, adj, raw, amount, volume, caps, fin, lim,
                     limit_pct_conservative=lim_cons, scale=adj.get("scale"),
                     ca_events=ca_events, adjust_events=adjust_events)


def coverage_stats(con, asof, stocks, fin_map):
    """Aggregate unknown-state coverage and structural gap statistics.

    R3-FIX-2 adds explicit delisted-stock structural coverage (gbbq / f242 /
    f239 / f264 by board) and universe-wide f239/f264 coverage so the report
    can no longer present a near-zero survivorship gap as unbiased.
    """
    total = len(stocks)
    main = [s for s in stocks if s["is_main"]]
    main_active = [s for s in main if s["is_active"]]
    gbbq_rows = con.execute(
        "SELECT COUNT(*), MIN(date), MAX(date) FROM share_capital WHERE source='gbbq'").fetchone()
    gpcw_rows = con.execute(
        "SELECT COUNT(*), MIN(date), MAX(date) FROM share_capital WHERE source='gpcw'").fetchone()
    gbbq_nonpos = con.execute(
        "SELECT COUNT(*) FROM share_capital WHERE source='gbbq' AND (float_a_shares IS NULL OR float_a_shares<=0)").fetchone()[0]
    gpcw_nonpos = con.execute(
        "SELECT COUNT(*) FROM share_capital WHERE source='gpcw' AND (float_a_shares IS NULL OR float_a_shares<=0)").fetchone()[0]
    last_by_symbol = {r[0]: r[1] for r in con.execute(
        "SELECT symbol,MAX(date) FROM share_capital WHERE source='gbbq' AND date<=? GROUP BY symbol", (int(asof),))}
    gbbq_max = int(gbbq_rows[2]) if gbbq_rows[2] is not None else None
    lagging = sum(1 for s in stocks if last_by_symbol.get(s["symbol"], 0) < (gbbq_max or 0))
    at_max = sum(1 for s in stocks if gbbq_max and last_by_symbol.get(s["symbol"], 0) == gbbq_max)
    after_max = sum(1 for s in stocks if last_by_symbol.get(s["symbol"], 0) > (gbbq_max or 0))
    lag_sessions = con.execute(
        "SELECT COUNT(*) FROM trading_calendar WHERE is_trading=1 AND date>? AND date<=?",
        (gbbq_max or 0, int(asof))).fetchone()[0]
    # f242 coverage among symbols with any PIT financial record
    symbols_with_fin = sum(1 for s in stocks if any(
        r["f242"] > 0 for r in fin_map.get(s["symbol"], [])))
    # --- R3-FIX-2: delisted structural coverage and f239/f264 coverage ---
    delisted_rows = con.execute("""
        SELECT board, COUNT(*),
               SUM(CASE WHEN symbol IN (SELECT DISTINCT symbol FROM share_capital
                                        WHERE source='gbbq' AND float_a_shares>0) THEN 1 ELSE 0 END),
               SUM(CASE WHEN symbol IN (SELECT DISTINCT symbol FROM financials
                                        WHERE avail_date>0 AND f242>0) THEN 1 ELSE 0 END),
               SUM(CASE WHEN symbol IN (SELECT DISTINCT symbol FROM financials
                                        WHERE avail_date>0 AND f239>0) THEN 1 ELSE 0 END),
               SUM(CASE WHEN symbol IN (SELECT DISTINCT symbol FROM financials
                                        WHERE avail_date>0 AND f264>0) THEN 1 ELSE 0 END),
               SUM(CASE WHEN symbol IN (SELECT DISTINCT symbol FROM financials
                                        WHERE avail_date>0 AND f239>0 AND f264>0) THEN 1 ELSE 0 END)
        FROM stocks WHERE active_status='delisted'
        GROUP BY board ORDER BY COUNT(*) DESC
    """).fetchall()
    delisted_by_board = [
        dict(board=str(r[0] or ""), total=int(r[1] or 0),
             gbbq_positive_symbols=int(r[2] or 0), f242_positive_symbols=int(r[3] or 0),
             f239_positive_symbols=int(r[4] or 0), f264_positive_symbols=int(r[5] or 0),
             f239_f264_both_symbols=int(r[6] or 0))
        for r in delisted_rows
    ]
    delisted_total = sum(x["total"] for x in delisted_by_board)
    delisted_gbbq = sum(x["gbbq_positive_symbols"] for x in delisted_by_board)
    delisted_f242 = sum(x["f242_positive_symbols"] for x in delisted_by_board)
    delisted_f239 = sum(x["f239_positive_symbols"] for x in delisted_by_board)
    delisted_f264 = sum(x["f264_positive_symbols"] for x in delisted_by_board)
    delisted_both = sum(x["f239_f264_both_symbols"] for x in delisted_by_board)

    def _universe_count(cond):
        return int(con.execute(
            f"""SELECT COUNT(DISTINCT s.symbol) FROM stocks s
                WHERE s.active_status!='new_no_bars' AND EXISTS (
                    SELECT 1 FROM financials f WHERE f.symbol=s.symbol
                    AND f.avail_date>0 AND f.report_date<=? AND {cond})""",
            (int(asof),)).fetchone()[0])

    uni_f239 = _universe_count("f.f239>0")
    uni_f264 = _universe_count("f.f264>0")
    uni_both = _universe_count("f.f239>0 AND f.f264>0")
    active_st_2016_2020 = int(con.execute("""
        SELECT COUNT(DISTINCT s.symbol) FROM stocks s
        JOIN daily_prices p ON p.symbol=s.symbol
        WHERE s.active_status='active'
          AND (UPPER(COALESCE(s.name,'')) LIKE '%ST%' OR COALESCE(s.name,'') LIKE '%退%')
          AND p.date BETWEEN 20160101 AND 20201231 AND p.volume_shares>0
    """).fetchone()[0])
    current_st_active = int(con.execute("""
        SELECT COUNT(*) FROM stocks WHERE active_status='active'
          AND (UPPER(COALESCE(name,'')) LIKE '%ST%' OR COALESCE(name,'') LIKE '%退%')
    """).fetchone()[0])
    current_st_main_active = int(con.execute("""
        SELECT COUNT(*) FROM stocks WHERE active_status='active' AND board IN ('SH_MAIN','SZ_MAIN')
          AND (UPPER(COALESCE(name,'')) LIKE '%ST%' OR COALESCE(name,'') LIKE '%退%')
    """).fetchone()[0])

    def _cov(num, den):
        return round(float(num) / max(1, int(den)), 6)

    return dict(
        asof=int(asof),
        stocks_total=total,
        mainboard_total=len(main),
        mainboard_active=len(main_active),
        historical_st_coverage=0.0,
        historical_st_status="unknown",
        historical_st_status_enum=["known_risk_warning", "known_normal", "unknown"],
        historical_st_note=("本地库无历史逐日ST/简称变更表；任何历史时点ST状态标为 unknown，"
                            "禁止以2026现名ST/退过滤或倒填历史；主基线为宽边界，不读取当前ST名称过滤"),
        historical_st_limit_pct_rule=("按(交易所,板块,日期,已知状态)查询历史有效限价版本表；"
                                      "主板正常10%，历史ST状态unknown时按上下界分层："
                                      "乐观上界10%，保守下界5%(2026-07-06前)；"
                                      "2026-07-06起沪深主板风险警示统一10%；创业板2020-08-24起20%，此前10%/ST 5%待日状态；"
                                      "当前ST名称与当前5%限制禁止倒填历史（G6未知边界）"),
        limit_rule_policy="optimistic_upper_vs_conservative_lower_bounds",
        szse_risk_warning_rule_verified=True,
        exchange_rule_registry=build_rule_registry(),
        current_st_name_active_symbols=current_st_active,
        current_st_name_mainboard_active_symbols=current_st_main_active,
        active_current_st_trading_2016_2020=active_st_2016_2020,
        historical_margin_coverage=0.0,
        historical_margin_note="本地库无历史逐日官方两融资格表；仅XG3固定样本20261218有单日快照",
        historical_free_float_coverage=0.0,
        historical_free_float_note="FINANCE(46) 历史自由流通股本缺失；旧公式缺失放行并记录缺口",
        f242_symbol_coverage=_cov(symbols_with_fin, total),
        f239_symbol_coverage=_cov(uni_f239, total),
        f264_symbol_coverage=_cov(uni_f264, total),
        f239_f264_both_symbols=uni_both,
        f239_f264_denominator=total,
        f239_f264_both_coverage=_cov(uni_both, total),
        f239_symbols=uni_f239,
        f264_symbols=uni_f264,
        delisted_total=delisted_total,
        delisted_by_board=delisted_by_board,
        delisted_gbbq_positive_symbols=delisted_gbbq,
        delisted_gbbq_positive_coverage=_cov(delisted_gbbq, delisted_total),
        delisted_f242_positive_symbols=delisted_f242,
        delisted_f242_positive_coverage=_cov(delisted_f242, delisted_total),
        delisted_f239_positive_symbols=delisted_f239,
        delisted_f239_positive_coverage=_cov(delisted_f239, delisted_total),
        delisted_f264_positive_symbols=delisted_f264,
        delisted_f264_positive_coverage=_cov(delisted_f264, delisted_total),
        delisted_f239_f264_both_symbols=delisted_both,
        delisted_f239_f264_both_coverage=_cov(delisted_both, delisted_total),
        delisted_sensitivity_note=("基线cap/holder门槛会结构性剔除退市股；"
                                   "*_price_only_all vs *_price_only_active 为无股本/户数门槛纯价量对照"),
        gbbq_rows=int(gbbq_rows[0] or 0),
        gbbq_min_date=gbbq_rows[1],
        gbbq_max_date=gbbq_rows[2],
        gbbq_nonpositive_rows=int(gbbq_nonpos or 0),
        gbbq_symbols_at_global_max=int(at_max),
        gbbq_symbols_before_global_max=int(lagging),
        gbbq_lagging_share=_cov(lagging, total),
        gbbq_symbols_after_global_max=int(after_max),
        gbbq_after_max_date_coverage=_cov(after_max, total),
        gbbq_lag_sessions_after_max=int(lag_sessions or 0),
        gbbq_lag_note=("gbbq 全库末日为 20261127，相对行情截止日 20261225 滞后；"
                       "gbbq_lagging_share 指末日早于全库 gbbq 最大日期的标的占比，"
                       "gbbq_after_max_date_coverage 为 20261127 之后增量覆盖率"),
        gpcw_rows=int(gpcw_rows[0] or 0),
        gpcw_min_date=gpcw_rows[1],
        gpcw_max_date=gpcw_rows[2],
        gpcw_nonpositive_rows=int(gpcw_nonpos or 0),
        gpcw_note=("gpcw 为报告期末日而非公告日；默认不用于 PIT，启用时按 financials known 生效"
                   "（load_share_capital_series 以 known 作为索引日期）"),
    )
