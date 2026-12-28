"""Causal multiplicative price adjustment shared by research modules.

The raw database stores unadjusted OHLC in cents and ``adjust_events`` cash
amounts in yuan per share.  This module intentionally has no third-party
dependencies so every research entry point can use the exact same rules:

* ex-rights reference prices are rounded half-up to the nearest cent after
  each event, in ``(date, seq)`` order;
* adjusted prices are ``raw * cumulative_multiplier`` where an event on bar
  ``i`` only scales bar ``i`` and later bars.  History before the event is
  never rewritten, which makes every prefix invariant to later events.
"""

from bisect import bisect_left
from decimal import Decimal, ROUND_HALF_UP


def _dec(value):
    if isinstance(value, Decimal):
        return value
    return Decimal(str(round(float(value), 6)))


def round_half_up_int(value):
    """Round a numeric value to an integer using ROUND_HALF_UP."""
    return int(_dec(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def apply_ex_rights(prev_close_raw, m_factor, c_amount):
    """Apply one corporate action to a previous close quoted in cents.

    ``m_factor`` is the share conversion ratio and ``c_amount`` is cash per
    share in yuan (negative for rights issues).  Returns the integer ex-rights
    reference price in cents.
    """
    factor = _dec(m_factor)
    if factor <= 0:
        raise ValueError("m_factor 必须为正数")
    if c_amount is None:
        cash = Decimal("0")
    else:
        cash = _dec(c_amount)
    price = _dec(prev_close_raw)
    price = (price - cash * Decimal("100")) / factor
    price = price.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    if price <= 0:
        raise ValueError("除权参考价非正")
    return int(price)


def ex_rights_reference(prev_close_raw, events):
    """Iteratively convert a previous raw close through dated events.

    ``events`` is an iterable of ``(m_factor, c_amount)`` pairs already in
    effective order.  Each step is rounded to cents, matching ``simulate.py``.
    """
    price = prev_close_raw
    for factor, cash in events:
        price = apply_ex_rights(price, factor, cash)
    return int(price)


def causal_adjust(dates, opens, highs, lows, closes, events):
    """Build causal multiplicative adjusted OHLC series and raw references.

    All price inputs are in the same unit (the research pipeline uses cents);
    ``events`` are ``(date, m_factor, c_amount)`` tuples ordered by date and
    seq.  Events on or before the first available bar are ignored because
    there is no previous close in the input window, matching the existing
    factors/weekly-pool behaviour.  ``ref_raw`` is the ex-rights reference
    price in raw cents for every bar; bar 0 uses its own raw close.
    """
    dates = [int(x) for x in dates]
    opens = list(opens)
    highs = list(highs)
    lows = list(lows)
    closes = list(closes)
    n = len(dates)
    if not (len(opens) == len(highs) == len(lows) == len(closes) == n):
        raise ValueError("OHLC 长度不一致")
    if n == 0:
        return dict(open_adj=[], high_adj=[], low_adj=[], close_adj=[],
                    ref_raw=[], scale=[])
    for i in range(1, n):
        if dates[i] <= dates[i - 1]:
            raise ValueError("日期必须严格递增")
    for value in closes:
        if _dec(value) <= 0:
            raise ValueError("原始收盘价必须为正")

    by_index = {}
    for event in events:
        ev_date, factor, cash = event
        if factor is None or float(factor) <= 0:
            raise ValueError("m_factor 必须为正数")
        j = bisect_left(dates, int(ev_date))
        if j <= 0 or j >= n:
            continue
        by_index.setdefault(j, []).append((factor, cash))

    refs = [int(round(float(closes[0])))]
    scales = [1.0]
    scale = 1.0
    for i in range(1, n):
        prev_close = closes[i - 1]
        applied = by_index.get(i)
        if applied:
            ref = ex_rights_reference(prev_close, applied)
            scale *= float(prev_close) / float(ref)
        else:
            ref = int(round(float(prev_close)))
        refs.append(ref)
        scales.append(scale)

    return dict(
        open_adj=[float(v) * s for v, s in zip(opens, scales)],
        high_adj=[float(v) * s for v, s in zip(highs, scales)],
        low_adj=[float(v) * s for v, s in zip(lows, scales)],
        close_adj=[float(v) * s for v, s in zip(closes, scales)],
        ref_raw=refs,
        scale=scales,
    )
