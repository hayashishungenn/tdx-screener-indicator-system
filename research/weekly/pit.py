"""Point-in-time financial visibility helpers shared by research scripts."""

import math
from datetime import date


def parse_f314_date(value, report_date=None):
    """Convert Tongdaxin ``f314`` (YYMMDD) to integer YYYYMMDD or ``None``.

    Rules agreed for this stage:
    * ``NULL``, non-finite, ``<= 0`` and ``>= 991231`` are unknown;
    * values in ``[900000, 991231)`` belong to 1990-1999 and use ``19YY``;
    * all other valid six-digit values use ``20YY``.

    ``report_date`` is accepted for callers that may later refine century
    inference, but the explicit range rule above is deterministic on its own.
    """
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    number = int(round(number))
    if number <= 0 or number >= 991231:
        return None
    text = f"{number:06d}"
    yy, month, day = int(text[:2]), int(text[2:4]), int(text[4:6])
    year = 1900 + yy if yy >= 90 else 2000 + yy
    try:
        date(year, month, day)
    except ValueError:
        return None
    return year * 10000 + month * 100 + day


def parse_f314_series(values):
    """Apply :func:`parse_f314_date` to an iterable, preserving positions."""
    return [parse_f314_date(value) for value in values]


def known_financial_date(avail_date, ann_date):
    """Return ``max(avail_date, ann_date)`` as YYYYMMDD, or ``None``.

    ``ann_date`` must already be parsed (``None`` means unknown).  An unknown
    announcement date falls back to the availability date, matching the
    repository's conservative availability rule.
    """
    if avail_date is None:
        return None
    try:
        available = float(avail_date)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(available) or available <= 0:
        return None
    available = int(round(available))
    if ann_date is None or (isinstance(ann_date, float) and not math.isfinite(ann_date)):
        return available
    return max(available, int(round(float(ann_date))))


def _table_columns(con, table):
    return {row[1] for row in con.execute(f"PRAGMA table_info({table})")}


def _share_capital_select(columns, where):
    total_expr = "total_shares" if "total_shares" in columns else "NULL"
    source_expr = "source" if "source" in columns else "'gbbq'"
    seq_expr = "seq" if "seq" in columns else "0"
    return (
        "SELECT symbol,date,float_a_shares,"
        f"{total_expr} AS total_shares,{source_expr} AS source,{seq_expr} AS seq "
        f"FROM share_capital WHERE {where} "
        "AND float_a_shares IS NOT NULL AND float_a_shares > 0 "
        "ORDER BY symbol,date"
    )


def _gpcw_visibility(con, symbols, asof):
    """Map ``(symbol, report_date) -> known`` for gpcw rows visible by asof."""
    if not symbols or "financials" not in {
        r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }:
        return {}
    fin_cols = _table_columns(con, "financials")
    if not {"symbol", "report_date", "avail_date"}.issubset(fin_cols):
        return {}
    f314_expr = "f314" if "f314" in fin_cols else "NULL"
    marks = ",".join("?" for _ in symbols)
    rows = con.execute(
        f"SELECT symbol,report_date,avail_date,{f314_expr} AS f314 "
        f"FROM financials WHERE symbol IN ({marks}) AND avail_date>0 "
        "AND report_date<=?",
        (*symbols, int(asof)),
    ).fetchall()
    visible = {}
    for symbol, report_date, avail_date, f314 in rows:
        ann = parse_f314_date(f314, report_date)
        known = known_financial_date(avail_date, ann)
        if known is None or known > asof:
            continue
        key = (str(symbol), int(round(float(report_date))))
        previous = visible.get(key)
        if previous is None or known > previous:
            visible[key] = known
    return visible


def _row_value(row):
    return (round(float(row["float_a_shares"]), 4),
            round(float(row["total_shares"]), 4) if row.get("total_shares") is not None else None)


def _resolve_share_capital_series(con, asof, *, allow_gpcw=False, anomalies_out=None):
    """Resolve PIT share capital with 3-level priority.

    Priority: (effective / disclosure-visible date, report period end date,
    change sequence).  A later-effective gbbq change supersedes an older-period
    gpcw report disclosed later (the stale report is dropped).  Multiple
    conflicting rows at the same effective date that cannot be disambiguated by
    report period / seq are marked ``status='unknown'`` and recorded in
    ``anomalies_out``; they are never filled with an arbitrary value.
    """
    asof = int(asof)
    anomalies = anomalies_out if anomalies_out is not None else []
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "share_capital" not in tables:
        return {}
    columns = _table_columns(con, "share_capital")
    if not {"symbol", "date", "float_a_shares"}.issubset(columns):
        return {}
    has_source = "source" in columns
    has_seq = "seq" in columns
    where = "date<=?" + (" AND source='gbbq'" if has_source else "")
    candidates = {}
    for symbol, day, float_shares, total_shares, source, seq in con.execute(
        _share_capital_select(columns, where), (asof,)
    ).fetchall():
        symbol = str(symbol)
        day = int(day)
        rec = {
            "symbol": symbol, "date": day, "report_date": day,
            "float_a_shares": float(float_shares),
            "total_shares": float(total_shares) if total_shares is not None else None,
            "source": str(source or "gbbq"), "known": day,
            "seq": int(seq or 0),
        }
        candidates.setdefault((symbol, day), []).append(rec)
    if allow_gpcw and has_source:
        gpcw_rows = con.execute(
            _share_capital_select(columns, "date<=? AND source='gpcw'"), (asof,)
        ).fetchall()
        symbols = sorted({str(r[0]) for r in gpcw_rows})
        visible = _gpcw_visibility(con, symbols, asof)
        for symbol, day, float_shares, total_shares, source, seq in gpcw_rows:
            symbol = str(symbol)
            day = int(day)
            known = visible.get((symbol, day))
            if known is None:
                continue
            rec = {
                "symbol": symbol, "date": int(known), "report_date": int(day),
                "float_a_shares": float(float_shares),
                "total_shares": float(total_shares) if total_shares is not None else None,
                "source": "gpcw", "known": int(known),
                "seq": int(seq or 0),
            }
            candidates.setdefault((symbol, int(known)), []).append(rec)
    # Resolve each (symbol, effective/visible date) group in explicit
    # (symbol, day) order; R6 removes reliance on SQLite/dict insertion order
    # for gpcw stale-report elimination against prior gbbq changes.
    series = {}
    for (symbol, day), rows in sorted(candidates.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        # Stale gpcw rule: a gbbq change effective after the report period and
        # on/before the report visibility date supersedes the older report.
        gbbq_eff_dates = [r["date"] for r in rows if r["source"] == "gbbq"]
        # also consider gbbq already in series for this symbol (earlier dates)
        prior_gbbq = [x["date"] for x in series.get(symbol, [])
                      if x.get("source") == "gbbq" and x.get("status") != "unknown"]
        filtered = []
        for r in rows:
            if r["source"] == "gpcw":
                if any(int(r["report_date"]) < gd <= int(r["known"])
                       for gd in gbbq_eff_dates + prior_gbbq):
                    continue
            filtered.append(r)
        if not filtered:
            continue
        # Priority: report_date desc, seq desc, source gbbq tie-break.
        best_priority = max((int(r["report_date"]), int(r["seq"]),
                             1 if r["source"] == "gbbq" else 0) for r in filtered)
        top = [r for r in filtered
               if (int(r["report_date"]), int(r["seq"]),
                   1 if r["source"] == "gbbq" else 0) == best_priority]
        distinct_values = {_row_value(r) for r in top}
        if len(distinct_values) > 1:
            key = f"share_capital_conflict:{symbol}:{day}"
            anomaly = dict(
                key=key, symbol=symbol, date=int(day),
                report_date=int(top[0]["report_date"]), seq=int(top[0]["seq"]),
                sources=sorted({r["source"] for r in top}),
                distinct_rows=len(distinct_values),
                reason="same effective date with conflicting share values and no higher-priority disambiguator",
            )
            anomalies.append(anomaly)
            chosen = dict(filtered[0])
            chosen.update(dict(float_a_shares=None, total_shares=None,
                               status="unknown", anomaly_key=key))
        else:
            # Prefer gbbq metadata when values agree
            chosen = dict(top[0])
            chosen["status"] = "known"
            if len(top) > 1:
                chosen["deduplicated_rows"] = len(top)
        series.setdefault(symbol, []).append(chosen)
    for symbol in series:
        series[symbol].sort(key=lambda row: (row["date"], row.get("report_date", row["date"]),
                                             row.get("seq", 0), row["source"]))
    return series


def load_latest_share_capital(con, asof, *, allow_gpcw=False, anomalies_out=None):
    """Load point-in-time positive float shares per symbol (R5 priority rules)."""
    series = _resolve_share_capital_series(con, asof, allow_gpcw=allow_gpcw,
                                           anomalies_out=anomalies_out)
    latest = {}
    for symbol, rows in series.items():
        if not rows:
            continue
        last = rows[-1]
        latest[symbol] = dict(last)
    return latest


def latest_share_capital(con, symbol, asof, *, allow_gpcw=False):
    """Return the latest visible positive float-share row for one symbol."""
    return load_latest_share_capital(con, asof, allow_gpcw=allow_gpcw).get(str(symbol))


def load_share_capital_series(con, asof, *, allow_gpcw=False, anomalies_out=None):
    """Load all visible float-share rows per symbol ordered by effective date."""
    return _resolve_share_capital_series(con, asof, allow_gpcw=allow_gpcw,
                                         anomalies_out=anomalies_out)
