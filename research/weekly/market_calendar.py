"""Trading-calendar guard for known non-session rows in local databases."""

import warnings


# SSE's 2019 holiday notice confirms that 2018-12-31 was closed; the local
# database still stores is_trading=1 for this row.  Keep an explicit registry
# so every research entry point treats it the same way and warns instead of
# silently accepting it as a session.
KNOWN_MARKET_CLOSURES = {
    20181231: "SSE 2019 holiday notice (2018-12-31 closed)",
}


def is_known_closure(day):
    return int(day) in KNOWN_MARKET_CLOSURES


def warn_known_closure(day, context="trading_calendar"):
    day = int(day)
    if day in KNOWN_MARKET_CLOSURES:
        warnings.warn(
            f"{context}: {day} is a known market closure "
            f"({KNOWN_MARKET_CLOSURES[day]}); excluded as a trading day",
            RuntimeWarning,
            stacklevel=3,
        )


def filter_trading_rows(rows, context="trading_calendar"):
    """Convert ``(date, is_trading)`` rows into a de-duplicated session list."""
    seen = set()
    out = []
    for day, flag in rows:
        day = int(day)
        if flag == 1:
            if day in KNOWN_MARKET_CLOSURES:
                warn_known_closure(day, context)
                continue
            if day not in seen:
                seen.add(day)
                out.append(day)
    out.sort()
    return out


def load_trading_days(con, end=None, start=None, context="trading_calendar"):
    """Load confirmed trading sessions from ``trading_calendar`` safely."""
    clauses = []
    params = []
    if start is not None:
        clauses.append("date>=?")
        params.append(int(start))
    if end is not None:
        clauses.append("date<=?")
        params.append(int(end))
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = con.execute(
        "SELECT date,is_trading FROM trading_calendar" + where + " ORDER BY date",
        params,
    ).fetchall()
    return filter_trading_rows(rows, context=context)


def is_trading_day(con, day, context="trading_calendar"):
    day = int(day)
    row = con.execute(
        "SELECT is_trading FROM trading_calendar WHERE date=?", (day,)
    ).fetchone()
    if row is None or row[0] != 1:
        return False
    if day in KNOWN_MARKET_CLOSURES:
        warn_known_closure(day, context)
        return False
    return True
