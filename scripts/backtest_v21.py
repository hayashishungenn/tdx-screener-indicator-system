"""Reproduce the V2.1 signal and execution study against a read-only stockdata database."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import sqlite3

import numpy as np
import pandas as pd

from tdx_engine import (
    TDXParser, build_func_table, fn_ref, split_top_level_commas, to_arr, tokenize,
)


ROOT = Path(__file__).resolve().parents[1]
HORIZONS = (5, 10, 20, 60, 120)
NET_FACTOR = (1 - 0.001) / (1 + 0.001)
WARMUP = 20140101
BSE_OPEN = 20211115
# SSE's 2019 holiday notice confirms this stockdata calendar row is a closure.
CALENDAR_CLOSURES = (20181231,)
SIGNAL_NAMES = ("XG1", "XG2", "XG3")
V22_VARIANTS = {
    "XG1": {"XG1:base": ("FIN_OK AND ",)},
    "XG2": {
        "XG2:base": ("FIN_OK AND ", "BAVG<=-15 AND "),
        "XG2:depth": ("FIN_OK AND ",),
        "XG2:finance": ("BAVG<=-15 AND ",),
    },
}
V23_VARIANTS = {
    name: {
        f"{name}:v22": (("FIN_OK AND ", "FIN_22 AND "), "NO_CRS AND "),
        f"{name}:profit": ("NO_CRS AND ",),
        f"{name}:crash": (("FIN_OK AND ", "FIN_22 AND "),),
        f"{name}:profit_amount": (("FIN_OK AND ", "NP_VAL>0 AND FIN_22 AND "),),
    }
    for name in ("XG1", "XG2")
}
VARIANT_NAMES = {label for version in (V22_VARIANTS, V23_VARIANTS)
                 for variants in version.values() for label in variants}
V23_EXITS = ("sell_def", "sell_own_def", "sell_pct10", "sell_pct08")
PRICE_LABELS = ("对子顶", "豹子顶", "对子底", "豹子底")
PRICE_SELL_LABELS = {"▼对子顶卖出": "对子顶", "▼豹子顶卖出": "豹子顶"}
INDEX_SYMBOLS = ("sh000001", "sh000300", "sz399001", "sz399006", "sh000688")


def asof(dates, rows):
    """Rows are sorted by effective date, then source priority."""
    result = np.full(len(dates), np.nan)
    if rows:
        effective, values = np.asarray(rows).T
        idx = np.searchsorted(effective, dates, side="right") - 1
        available = idx >= 0
        result[available] = values[idx[available]]
    return result


def market_calendar(db, end):
    dates = np.asarray(db.execute(
        "SELECT date FROM trading_calendar WHERE date BETWEEN ? AND ? AND is_trading=1 ORDER BY date",
        (WARMUP, end),
    ).fetchall(), dtype=int).ravel()
    return dates[~np.isin(dates, CALENDAR_CLOSURES)]


def latest_report(rows, field):
    """Keep the greatest report period disclosed so far, including disclosure ties."""
    current = 0
    available = []
    for disclosure, period, shares, holders in rows:
        value = (shares, holders)[field]
        if period >= current and value is not None and value > 0:
            current = period
            available.append((disclosure, value))
    return available


def rescale_prices(raw, dates, events):
    """Use only events effective on or before each bar, without final-date backfill."""
    previous = np.r_[np.nan, raw[:-1, 3]]
    reference = previous.copy()
    multiplier = np.ones(len(dates))
    for date, multiple, cash in events:
        row = np.searchsorted(dates, date)
        if not 0 < row < len(dates):
            continue
        if multiple is None or cash is None or multiple <= 0:
            raise ValueError(f"Invalid corporate action on {date}")
        reference[row] = (reference[row] - cash) / multiple
    event = (reference != previous) & np.isfinite(previous)
    valid_event = event & (reference > 0)
    invalid = int(np.count_nonzero(event & ~valid_event))
    multiplier[valid_event] = previous[valid_event] / reference[valid_event]
    adjusted = raw * np.cumprod(multiplier)[:, None]
    reference[~valid_event] = previous[~valid_event]
    return adjusted, reference, invalid


def market_limits(raw, reference, dates, board, bar_age):
    """Infer daily price limits in cents and pre-July-2026 5% ST behavior."""
    hi, lo = np.rint(raw[:, 1:3].T * 100)
    ref = np.floor(reference * 100 + 0.5000001)
    chi20 = (board == "CHINEXT") & (dates >= 20200824)
    reg_main = (board in ("SH_MAIN", "SZ_MAIN")) & (dates >= 20230410)
    no_limit = (bar_age < 5) & (chi20 | reg_main | (board == "STAR"))
    no_limit |= (bar_age == 0) & (board == "BSE") & (dates >= BSE_OPEN)
    band = np.where(chi20 | (board == "STAR"), 20, 30 if board == "BSE" else 10)
    up5 = np.maximum(ref + 1, np.floor((ref * 105 + 50) / 100))
    down5 = np.minimum(ref - 1, np.floor((ref * 95 + 50) / 100))
    within5 = (lo >= down5) & (hi <= up5)
    touch5 = (hi == up5) | (lo == down5)
    eligible = (band == 10) & ~no_limit & (dates < 20260706) & (bar_age >= 5)
    pos = np.arange(len(dates))
    last_break = np.maximum.accumulate(np.where(eligible & within5, -1, pos))
    touches = np.cumsum(eligible & within5 & touch5)
    since = np.maximum(last_break, pos - 20)
    proxy = eligible & (touches - np.where(since >= 0, touches[since], 0) >= 2)
    # The day of a 5% one-price print is also unusable at that price in the model.
    band = np.where(proxy | (eligible & within5 & touch5 & (hi == lo)), 5, band)
    up = np.maximum(ref + 1, np.floor((ref * (100 + band) + 50) / 100))
    down = np.minimum(ref - 1, np.floor((ref * (100 - band) + 50) / 100))
    return proxy, no_limit, band, up, down


def market_flags(raw, reference, dates, board, bar_age):
    """Infer observable opening order constraints."""
    proxy, no_limit, _, up, down = market_limits(raw, reference, dates, board, bar_age)
    op = np.rint(raw[:, 0] * 100)
    return proxy, ~no_limit & (op >= up), ~no_limit & (op <= down)


def profit_history(db, symbol, dates, end, include_net=False):
    net_columns = ", f095, f097" if include_net else ""
    reports = db.execute(
        f"""SELECT avail_date, report_date, f184, f096{net_columns} FROM financials
           WHERE symbol=? AND avail_date>=report_date AND avail_date<=?
           ORDER BY avail_date,report_date""", (symbol, end),
    )
    disclosed = {}
    direct, fallback, net, net_fallback = [], [], [], []
    newest = 0
    for available, period, growth, profit, *extra in reports:
        disclosed[period] = profit
        if period < newest:
            continue
        newest = period
        prior = disclosed.get(period - 10000)
        derived = (profit - prior) / abs(prior) * 100 if prior and profit is not None else np.nan
        direct.append((available, np.nan if growth is None else growth))
        fallback.append((available, derived))
        if include_net:
            total, minority = extra
            net.append((available, np.nan if profit is None else profit))
            parent_profit = total - minority if total is not None and minority is not None else np.nan
            net_fallback.append((available, parent_profit))
    series = [direct, fallback]
    if include_net:
        series.extend((net, net_fallback))
    return tuple(asof(dates, values) for values in series)


def load_stock(db, calendar, stock, end, v22=False, v23=False):
    symbol, code, name, board, status = stock
    rows = db.execute(
        """SELECT date,open_raw,high_raw,low_raw,close_raw,amount_yuan,volume_shares
           FROM daily_prices WHERE symbol=? AND date BETWEEN ? AND ? ORDER BY date""",
        (symbol, WARMUP, end),
    ).fetchall()
    if not rows:
        return None
    data = np.asarray(rows, dtype=np.float64)
    valid = (data[:, 6] > 0) & (data[:, 5] > 0) & (data[:, 1:5] > 0).all(axis=1)
    valid &= (data[:, 2] >= data[:, [1, 3, 4]].max(axis=1))
    valid &= (data[:, 3] <= data[:, [1, 2, 4]].min(axis=1))
    rejected = int((~valid).sum())
    data = data[valid]
    if not len(data):
        return None
    dates = data[:, 0].astype(int)
    day = np.searchsorted(calendar, dates)
    if (day == len(calendar)).any() or not np.array_equal(calendar[day], dates):
        raise ValueError(f"Price dates conflict with the trading calendar for {symbol}")
    raw = data[:, 1:5] / 100
    events = db.execute(
        """SELECT date,m_factor,c_amount FROM adjust_events
           WHERE symbol=? AND date BETWEEN ? AND ? ORDER BY date,source,seq""",
        (symbol, WARMUP, end),
    ).fetchall()
    price, reference, invalid_events = rescale_prices(raw, dates, events)
    finance = db.execute(
        """SELECT avail_date,report_date,f239,f242 FROM financials
           WHERE symbol=? AND avail_date>=report_date AND avail_date<=?
           ORDER BY avail_date,report_date""", (symbol, end),
    ).fetchall()
    shares = db.execute(
        """SELECT date,float_a_shares FROM share_capital
           WHERE symbol=? AND date<=? AND float_a_shares>0 AND source='gbbq' ORDER BY date""",
        (symbol, end),
    ).fetchall()
    # gpcw rows use report periods, not disclosure dates. Use f239 with avail_date.
    share_updates = sorted(
        [(d, 0, v) for d, v in latest_report(finance, 0)] +
        [(d, 1, v) for d, v in shares]
    )
    cap = asof(dates, [(d, v) for d, _, v in share_updates]) * raw[:, 3] / 1e8
    holders = asof(dates, latest_report(finance, 1))
    prior_count = db.execute(
        "SELECT count(*) FROM daily_prices WHERE symbol=? AND date<?", (symbol, WARMUP)
    ).fetchone()[0]
    age = prior_count + np.arange(len(data))
    proxy, up, down = market_flags(raw, reference, dates, board, age)
    result = {
        "symbol": symbol, "code": code, "name": name, "board": board, "status": status,
        "day": day, "dates": dates, "price": price, "amount": data[:, 5],
        "volume": data[:, 6], "cap": cap, "holders": holders, "proxy": proxy,
        "up": up, "down": down, "age": age, "rejected_bars": rejected,
        "invalid_events": invalid_events,
    }
    if v22 or v23:
        fields = ["profit_growth", "profit_fallback"]
        if v23:
            fields.extend(("profit_net", "profit_net_fallback"))
        result.update(zip(fields, profit_history(db, symbol, dates, end, include_net=v23)))
    if v23:
        result["raw"] = raw
    return result


def evaluate_formula(path, base, funcs, shape, variants=None, source=None):
    env = dict(base)
    labels = {}
    if source is None:
        source = path.read_text(encoding="utf-8-sig")
    clean = re.sub(r"\{[^}]*\}", " ", source)

    def eval_expr(expression):
        parser = TDXParser(tokenize(expression.strip()), env, funcs, shape)
        result = parser.parse()
        parser.eat("EOF")
        return result

    for item in clean.split(";"):
        if not item.strip():
            continue
        expression = split_top_level_commas(item.strip())[0]
        assignment = re.fullmatch(r"([\w]+)\s*(?::=|:)\s*(.+)", expression, re.S)
        if assignment:
            name, formula = assignment.groups()
            if name == "CAP_YI":
                if formula != "CAPITAL*CLOSE/1000000":
                    raise ValueError(f"Float-cap formula changed in {path}")
                env[name] = base["PIT_CAP_YI"]
            else:
                env[name.upper()] = eval_expr(formula)
            if name == "FIN_OK" and variants is V23_VARIANTS:
                env["FIN_22"] = eval_expr("IF(NP_YOY=0,1,NP_YOY>-20)")
            for label, removals in (variants or {}).get(name, {}).items():
                output = formula
                for change in removals:
                    condition, replacement = (change, "") if isinstance(change, str) else change
                    if output.count(condition) != 1:
                        raise ValueError(f"Could not isolate {condition!r} in {path}")
                    output = output.replace(condition, replacement, 1)
                env[label] = eval_expr(output)
        elif expression.upper().startswith("DRAWTEXT("):
            condition, _, label = split_top_level_commas(expression[9:-1])
            labels[label.strip("'")] = eval_expr(condition)
        elif not expression.upper().startswith(("STICKLINE(", "IF(", "DRAWICON(")):
            raise ValueError(f"Unexpected statement in {path.name}: {expression}")
    return env, labels


def variable_count(values, length):
    """Count true bars including today. A window of zero counts all history."""
    matches = np.isfinite(values) & (values != 0)
    prefix = np.vstack((np.zeros((1, matches.shape[1]), dtype=int), np.cumsum(matches, axis=0)))
    right = np.arange(1, len(prefix))[:, None]
    window = np.nan_to_num(length, nan=0).astype(int)
    left = np.where(window > 0, np.maximum(right - window, 0), 0)
    return np.where(np.isfinite(length), prefix[1:] - np.take_along_axis(prefix, left, axis=0), 0)


def evaluate_batch(batch, paths, v22=False, v23=False):
    is_financial = v22 or v23
    variants = V23_VARIANTS if v23 else V22_VARIANTS if v22 else None
    shape = (max(len(s["day"]) for s in batch), len(batch))
    codes = [s["code"] for s in batch]
    names = [s["name"] or "" for s in batch]

    def pack(key, component=None):
        result = np.full(shape, np.nan)
        for col, stock in enumerate(batch):
            values = stock[key] if component is None else stock[key][:, component]
            result[:len(values), col] = values
        return result

    base = dict(zip(("OPEN", "HIGH", "LOW", "CLOSE"), (pack("price", i) for i in range(4))))
    base.update(VOL=pack("volume") / 100, AMOUNT=pack("amount"), PIT_CAP_YI=pack("cap"), DRAWNULL=np.nan, PERIOD=5)
    proxy = pack("proxy")
    holders = np.nan_to_num(pack("holders"), nan=0)
    def financial_array(key):
        return np.nan_to_num(pack(key), nan=0, posinf=0, neginf=0)

    if is_financial:
        profit_growth = financial_array("profit_growth")
        profit_fallback = financial_array("profit_fallback")
    if v23:
        profit_net = financial_array("profit_net")
        net_fallback = financial_array("profit_net_fallback")
    funcs = build_func_table(shape, codes, names, pack("age") + 1)

    def ref(values, length):
        values = to_arr(values, shape)
        if np.isscalar(length):
            n = int(length)
            if n >= shape[0]:
                return np.full(shape, np.nan)
            return fn_ref(values, n)
        where = np.arange(shape[0])[:, None] - np.nan_to_num(length, nan=-1).astype(int)
        taken = np.take_along_axis(values, where.clip(0, shape[0] - 1), axis=0)
        return np.where(np.isfinite(length) & (where >= 0) & (where < shape[0]), taken, np.nan)

    def smooth(values, alpha):
        return pd.DataFrame(to_arr(values, shape)).ewm(alpha=alpha, adjust=False, ignore_na=True).mean().to_numpy()

    def finvalue(field):
        if is_financial and field == 184:
            return profit_growth
        if v23 and field == 96:
            return profit_net
        if field != 242:
            raise ValueError(f"Unsupported FINVALUE field {field}")
        return holders

    funcs.update(REF=ref, EMA=lambda x, n: smooth(x, 2 / (n + 1)),
                 SMA=lambda x, n, m: smooth(x, m / n), FINVALUE=finvalue,
                 NAMELIKE=lambda prefix: proxy if prefix == "ST" else np.zeros(shape))

    def finance(field):
        if field == 43:
            return profit_fallback
        if v23 and field == 30:
            return net_fallback
        raise ValueError(f"Unsupported FINANCE field {field}")

    if is_financial:
        funcs["FINANCE"] = finance
    if v23:
        scalar_count = funcs["COUNT"]
        funcs["COUNT"] = lambda x, n: (scalar_count(x, n) if np.isscalar(n)
                                      else variable_count(to_arr(x, shape), n))
    result = {}
    for path in paths:
        slot = path.name[:2]
        source = None
        if v23 and slot == "01":
            source, start, price_tail = path.read_text(encoding="utf-8-sig").partition("PT_OK:=")
        env, labels = evaluate_formula(path, base, funcs, shape, variants, source)
        if v23 and slot == "01" and start:
            raw_base = {**base, "HIGH": pack("raw", 1), "LOW": pack("raw", 2),
                        "CLOSE": pack("raw", 3), "PERIOD": 5, "TQFLAG": 0}
            _, price_labels = evaluate_formula(path, raw_base, funcs, shape, source=start + price_tail)
            labels.update({PRICE_SELL_LABELS.get(name, name): value for name, value in price_labels.items()})
        if slot in ("04", "05", "06"):
            xg = SIGNAL_NAMES[int(slot) - 4]
            result[xg] = env[xg]
            if variants:
                result.update({key: env[key] for key in variants[xg]})
                visible = (base["VOL"] > 0)
                if not np.array_equal((env[xg] > 0) & visible, result[xg + "_badge"] & visible):
                    raise ValueError(f"Main chart badges disagree with {xg}")
            branches = {
                "XG1": tuple(key for key in ("S_B3", "S_B1", "S_WQ") if key in env),
                "XG2": ("S_BIAS", "S_BB"),
                "XG3": ("S_A2", "S_WQ1"),
            }
            for branch in branches[xg]:
                result[f"{xg}:{branch}"] = (env[xg] > 0) & (env[branch] > 0)
            # Removing only the explicit exchange/ST gates through their formula inputs.
            unfiltered = funcs.copy()
            unfiltered["NAMELIKE"] = lambda _: np.zeros(shape)
            unfiltered["CODELIKE"] = lambda _: np.zeros(shape)
            ungated, _ = evaluate_formula(path, base, unfiltered, shape)
            result[xg + "_unrestricted"] = ungated[xg]
        elif slot == "01":
            result.update({"主图" + label: value for label, value in labels.items()})
            if is_financial:
                if "POOL1" in env:
                    result["XG1_badge"] = env["POOL1"] > 0
                    result["XG2_badge"] = env["POOL2"] > 0
                    result["TECHBUY"] = env["TECHBUY"]
                else:
                    result["XG1_badge"] = (labels["★极底[选]"] > 0) | (labels.get("★启动[选]", 0) > 0)
                    wave_badge = "波段底[观]" if "波段底[观]" in labels else "★波段底[选]"
                    result["XG2_badge"] = labels[wave_badge] > 0
                result["profit_yoy"] = env["NP_YOY"]
            if v23:
                result["profit_value"] = env["NP_VAL"]
                result["crash_ok"] = env["NO_CRS"]
                result["sharp_drops"] = funcs["COUNT"](base["CLOSE"] <= ref(base["CLOSE"], 1) * 0.905, 10)
                result["SELL_DEF"] = env["SELL_DEF"]
            result.update({k: env[k] for k in ("SELL_HOT", "SELL_DIV", "SELL_BRK")})
            result["MA60_below"] = base["CLOSE"] < env["MA60"]
            result["defense"] = env["防守线"]
        elif slot == "02":
            result.update({"深坑" + label: value for label, value in labels.items()})
            result["KDJ"] = env["波线"]
            result["bias"] = env["平均乖离"]
            for key in ("SELL_HOT", "SELL_DIV", "SELL_BRK"):
                if not np.array_equal(result[key], env[key], equal_nan=True):
                    raise ValueError(f"Main/subplot sell outputs differ for {key}")
        elif slot == "03":
            result.update({"量价" + label: value for label, value in labels.items()})
            result["flow"] = env["资金动能"]
            result["shrink"] = env["IS_SHRINK"]
            result["score"] = env["SCORE_5D"]
    return result


def entries(stock, signals):
    day = stock["day"]
    entry = signals + 1
    exists = entry < len(day)
    candidate = np.minimum(entry, len(day) - 1)
    next_day = exists & (day[candidate] == day[signals] + 1)
    filled = next_day & ~stock["up"][candidate]
    return entry, filled, next_day & ~filled


def exits(stock, target, end_day):
    """Exit at the first observed open after the target that is above limit-down."""
    day = stock["day"]
    tradeable = np.flatnonzero(~stock["down"])
    idx = np.searchsorted(day[tradeable], target)
    out = np.full(len(target), -1, dtype=int)
    filled = (idx < len(tradeable)) & (target <= end_day)
    out[filled] = tradeable[idx[filled]]
    return out


def trade_details(stock, mask, metrics, calendar, kind, v22=False, v23=False):
    signals = np.flatnonzero(mask)
    if not len(signals):
        return None
    day = stock["day"]
    op, _, low, close = stock["price"].T
    entry, filled, blocked = entries(stock, signals)
    sig = signals[filled]
    buy = entry[filled]
    frame = pd.DataFrame({
        "strategy": kind, "symbol": stock["symbol"], "board": stock["board"],
        "status_at_snapshot": stock["status"], "signal_date": calendar[day[signals]],
        "entry_state": np.where(filled, "filled",
                                np.where(blocked, "limit_up",
                                         np.where(day[signals] == len(calendar) - 1,
                                                  "window_end", "no_bar"))),
        "entry_date": np.nan,
    })
    frame.loc[filled, "entry_date"] = calendar[day[buy]]

    def record(label, target):
        sell = exits(stock, target, len(calendar) - 1)
        ok = sell >= 0
        traded = np.flatnonzero(filled)[ok]
        frame[label] = np.nan
        frame.loc[traded, label] = op[sell[ok]] / op[buy[ok]] * NET_FACTOR - 1
        if label in ("r60", "sell_any", "sell_brk", "sell_hot_div", "defense", "sell_no_hot",
                     "sell_half_hot", *V23_EXITS):
            frame[label + "_exit"] = np.nan
            frame[label + "_hold"] = np.nan
            frame[label + "_unresolved_delisted"] = False
            frame.loc[traded, label + "_exit"] = calendar[day[sell[ok]]]
            frame.loc[traded, label + "_hold"] = day[sell[ok]] - day[buy[ok]]
            frame.loc[np.flatnonzero(filled)[~ok & (target < len(calendar))],
                      label + "_unresolved_delisted"] = stock["status"] == "delisted"
        return sell

    for h in HORIZONS:
        record(f"r{h}", day[buy] + h)
    if kind not in SIGNAL_NAMES and kind not in VARIANT_NAMES:
        return frame

    deadline = day[buy] + 60
    sell_signals = {k: np.asarray(metrics[k], dtype=bool) for k in ("SELL_HOT", "SELL_DIV", "SELL_BRK")}
    variants = {
        "sell_any": sell_signals["SELL_HOT"] | sell_signals["SELL_DIV"] | sell_signals["SELL_BRK"],
        "sell_brk": sell_signals["SELL_BRK"],
        "sell_hot_div": sell_signals["SELL_HOT"] | sell_signals["SELL_DIV"],
        "sell_no_hot": sell_signals["SELL_DIV"] | sell_signals["SELL_BRK"],
    }

    def first_target(trigger):
        points = np.flatnonzero(trigger)
        next_idx = np.searchsorted(points, buy)
        padded = np.r_[day[points] + 1, len(calendar) + 61]
        return np.minimum(padded[next_idx], deadline)

    for label, tr in variants.items():
        record(label, first_target(tr))
    half = record("sell_half_hot", first_target(variants["sell_no_hot"]))
    hot = exits(stock, first_target(sell_signals["SELL_HOT"]), len(calendar) - 1)
    split = (half >= 0) & (hot >= 0) & (hot < half)
    frame.loc[np.flatnonzero(filled)[split], "sell_half_hot"] = (
        (op[hot[split]] + op[half[split]]) / (2 * op[buy[split]]) * NET_FACTOR - 1
    )
    defense_targets = first_target(variants["sell_any"])
    for i, (s, b) in enumerate(zip(sig, buy)):
        stop = min(np.searchsorted(day, day[s] + 11), len(day))
        defense = metrics["defense"][b:stop]
        broken = np.flatnonzero(close[b:stop] < defense * (1 if v23 else 0.97))
        if broken.size:
            defense_targets[i] = min(defense_targets[i], day[b + broken[0]] + 1)
    record("defense", defense_targets)
    if v23:
        record("sell_def", first_target(variants["sell_any"] | metrics["SELL_DEF"].astype(bool)))
        for label, levels in (("sell_own_def", low[sig] * 0.97),
                              ("sell_pct10", op[buy] * 0.90), ("sell_pct08", op[buy] * 0.92)):
            targets = first_target(variants["sell_any"])
            for i, (s, b, level) in enumerate(zip(sig, buy, levels)):
                end = s + 21 if label == "sell_own_def" else np.searchsorted(day, deadline[i])
                breaches = np.flatnonzero(close[b:end] < level)
                if breaches.size:
                    targets[i] = min(targets[i], day[b + breaches[0]] + 1)
            record(label, targets)
    frame["bias_le_m15"] = np.asarray(metrics["bias"])[signals] <= -15
    frame["kdj_lt25"] = np.asarray(metrics["KDJ"])[signals] < 25
    frame["flow_ge0"] = np.asarray(metrics["flow"])[signals] >= 0
    frame["shrink"] = np.asarray(metrics["shrink"])[signals] > 0
    frame["below_ma60"] = np.asarray(metrics["MA60_below"])[signals] > 0
    frame["cap_yi"] = stock["cap"][signals]
    frame["holders"] = stock["holders"][signals]
    frame["st5_proxy"] = stock["proxy"][signals]
    if v22 or v23:
        frame["bias_value"] = metrics["bias"][signals]
        frame["profit_yoy"] = metrics["profit_yoy"][signals]
        raw_growth = stock["profit_growth"][signals]
        derived = stock["profit_fallback"][signals]
        frame["profit_source"] = np.where(
            np.isfinite(raw_growth) & (raw_growth != 0), "f184",
            np.where(np.isfinite(derived), "derived_finance43", "zero_or_missing"),
        )
    if v23:
        frame["signal_amount"] = stock["amount"][signals]
        frame["profit_value"] = metrics["profit_value"][signals]
        frame["crash_ok"] = metrics["crash_ok"][signals].astype(bool)
        frame["sharp_drops_10"] = metrics["sharp_drops"][signals]
    frame["fixed60_mae"] = np.nan
    frame["sell_any_mae"] = np.nan
    filled_rows = np.flatnonzero(filled)
    for label, col in (("r60", "fixed60_mae"), ("sell_any", "sell_any_mae")):
        completed = frame[label + "_exit"].to_numpy()[filled]
        for i in np.flatnonzero(np.isfinite(completed)):
            end_pos = np.searchsorted(stock["dates"], completed[i])
            frame.at[filled_rows[i], col] = low[buy[i]:end_pos].min() / op[buy[i]] - 1
    return frame


def update_benchmark(stock, active, totals):
    day = stock["day"]
    op = stock["price"][:, 0]
    sig = np.flatnonzero(active & (stock["amount"] >= 3e7) & (stock["age"] >= 19))
    entry, filled, _ = entries(stock, sig)
    sig, buy = sig[filled], entry[filled]
    end_day = next(iter(totals.values())).shape[1] - 1
    for h in HORIZONS:
        sell = exits(stock, day[buy] + h, end_day)
        ok = sell >= 0
        trade_day = day[sig[ok]]
        ret = op[sell[ok]] / op[buy[ok]] * NET_FACTOR - 1
        scopes = {"ALL30": np.ones(len(ret), dtype=bool)}
        if stock["board"] != "BSE":
            scopes["SHSZ30"] = scopes["ALL30"]
            scopes["SHSZ50"] = stock["amount"][sig[ok]] >= 5e7
        for name, use in scopes.items():
            totals[name, h][0, trade_day[use]] += ret[use]
            totals[name, h][1, trade_day[use]] += 1


def metrics_for(values, horizon):
    valid = values[horizon].dropna()
    wins, losses = valid[valid > 0], valid[valid < 0]
    return {
        "signals": len(values), "entered": (values["entry_state"] == "filled").sum(),
        "limit_up": (values["entry_state"] == "limit_up").sum(),
        "observations": len(valid), "mean": valid.mean(), "median": valid.median(),
        "win_rate": (valid > 0).mean(), "p05": valid.quantile(0.05),
        "payoff": wins.mean() / -losses.mean() if len(losses) else np.nan,
    }


def summarize(events):
    rows = []
    by_filters = []
    paired = []
    names = ("r60", "sell_any", "sell_brk", "sell_hot_div", "sell_no_hot", "sell_half_hot", "defense")
    names += tuple(label for label in V23_EXITS if label in events.columns)
    for name, group in events.groupby("strategy", sort=True):
        core = name in SIGNAL_NAMES
        grouped = [("all", "all", group)]
        variant = name in VARIANT_NAMES
        if core or variant or name.endswith("_BSE"):
            grouped += [("year", k, v) for k, v in group.groupby(group["signal_date"] // 10000)]
            grouped += [("board", k, v) for k, v in group.groupby("board")]
        for dimension, bucket, sample in grouped:
            after = sample["signal_date"] >= 20231201
            subsets = [("all", sample)]
            if dimension == "all" and (core or variant):
                subsets += [("2015-2023", sample[~after]), ("2023-2026", sample[after]),
                            ("last_12m", sample[sample["signal_date"] >= 20251201])]
            for window, sel in subsets:
                for h in HORIZONS:
                    col = f"r{h}"
                    stats = metrics_for(sel, col)
                    excess = sel[col] - sel[f"benchmark{h}"]
                    rows.append({"strategy": name, "dimension": dimension, "bucket": bucket,
                                 "window": window, "horizon": h, **stats,
                                 "benchmark_same_dates": sel.loc[sel[col].notna(), f"benchmark{h}"].mean(),
                                 "mean_excess": excess.mean()})
                if not (core or variant) or dimension != "all":
                    continue
                # Compare exits on a common sample, including identical fill eligibility.
                complete = sel.dropna(subset=list(names))
                for label in names:
                    ret = complete[label]
                    paired.append({"strategy": name, "window": window, "exit_policy": label,
                                   **metrics_for(complete, label),
                                   "avg_hold": complete[label + "_hold"].mean(),
                                   "advantage_over_fixed60": (ret - complete["r60"]).mean(),
                                   "mae_median": (complete["fixed60_mae"].median() if label == "r60"
                                                  else complete["sell_any_mae"].median()
                                                  if label == "sell_any" else np.nan),
                                   "unpaired_completed": sel[label].notna().sum(),
                                   "unresolved_delisted": sel[label + "_unresolved_delisted"].sum()})
        if core:
            confirmations = ("bias_le_m15", "kdj_lt25", "flow_ge0", "shrink", "below_ma60")
            for window, sample in (("all", group), ("last_12m", group[group["signal_date"] >= 20251201])):
                for name_filter in ("none", *confirmations):
                    subset = sample if name_filter == "none" else sample[sample[name_filter].eq(True)]
                    for h in (20, 60):
                        by_filters.append({"strategy": name, "window": window,
                                           "confirmation": name_filter, "horizon": h,
                                           **metrics_for(subset, f"r{h}")})
    return pd.DataFrame(rows), pd.DataFrame(by_filters), pd.DataFrame(paired)


def index_study(db, paths, start, end):
    rows = []
    for symbol in INDEX_SYMBOLS:
        raw = np.asarray(db.execute(
            """SELECT date,open_raw,high_raw,low_raw,close_raw FROM index_daily
               WHERE symbol=? AND date BETWEEN ? AND ? ORDER BY date""",
            (symbol, WARMUP, end),
        ).fetchall(), dtype=float)
        dates = raw[:, 0].astype(int)
        price = raw[:, 1:] / 100
        shape = (len(dates), 1)
        base = {k: price[:, i:i + 1] for i, k in enumerate(("OPEN", "HIGH", "LOW", "CLOSE"))}
        base["DRAWNULL"] = np.nan
        funcs = build_func_table(shape, [symbol[2:]], [symbol], np.arange(len(dates))[:, None] + 1)

        def variable_ref(values, length):
            if np.isscalar(length):
                return fn_ref(values, length)
            index = np.arange(len(dates)) - np.nan_to_num(length[:, 0], nan=-1).astype(int)
            picked = values[index.clip(0, len(dates) - 1)]
            picked[~np.isfinite(length[:, 0]) | (index < 0) | (index >= len(dates))] = np.nan
            return picked

        funcs["REF"] = variable_ref
        for path in paths:
            _, labels = evaluate_formula(path, base, funcs, shape)
            for label, output in {"任意日": np.ones(shape), **labels}.items():
                signal = np.asarray(output).ravel().astype(bool) & (dates >= start)
                for h in HORIZONS:
                    idx = np.flatnonzero(signal)
                    idx = idx[idx + 1 + h < len(dates)]
                    ret = price[idx + 1 + h, 0] / price[idx + 1, 0] - 1
                    rows.append({
                        "symbol": symbol, "formula": path.stem, "label": label, "horizon": h,
                        "first_bar": int(dates[0]), "last_bar": int(dates[-1]),
                        "observations": len(ret), "mean": ret.mean() if len(ret) else np.nan,
                        "win_rate": (ret > 0).mean() if len(ret) else np.nan,
                    })
    return pd.DataFrame(rows)


def event_masks(result, stock, col, active):
    width = len(active)
    metrics = {name: value[:width, col] for name, value in result.items()}
    technical = active & (stock["amount"] >= 3e7)
    masks = {}
    for xg in (name for name in SIGNAL_NAMES if name in result):
        standard = metrics[xg].astype(bool)
        broad = metrics[xg + "_unrestricted"].astype(bool)
        masks[xg] = standard & active
        if stock["board"] == "BSE":
            masks[xg + "_BSE"] = broad & active & ~stock["proxy"]
        else:
            masks[xg + "_STproxy"] = broad & active & stock["proxy"]
    for key, value in metrics.items():
        if ":" in key:
            masks[key] = active & value.astype(bool)
        elif key.startswith(("主图", "深坑", "量价", "SELL_")):
            scope = active if key in ("SELL_DEF", "主图▼破防守") or key[2:] in PRICE_LABELS else technical
            masks[key] = scope & value.astype(bool)
    masks["SELL_ANY"] = technical & (
        metrics["SELL_HOT"].astype(bool) | metrics["SELL_DIV"].astype(bool) | metrics["SELL_BRK"].astype(bool)
    )
    return masks, metrics


def scan_batch(job):
    db_uri, universe, calendar, start, end, formula_paths, version = job
    v22, v23 = version == "2.2", version == "2.3"
    with sqlite3.connect(db_uri, uri=True) as db:
        batch = [load_stock(db, calendar, stock, end, v22=v22, v23=v23) for stock in universe]
    batch = [stock for stock in batch if stock is not None]
    rows, parts, counts = [], [], Counter()
    totals = {(scope, h): np.zeros((2, len(calendar))) for scope in ("ALL30", "SHSZ30", "SHSZ50")
              for h in HORIZONS}
    if not batch:
        return rows, None, counts, totals
    result = evaluate_batch(batch, formula_paths, v22=v22, v23=v23)
    for col, stock in enumerate(batch):
        board = stock["board"]
        active = stock["dates"] >= (max(start, BSE_OPEN) if board == "BSE" else start)
        if not active.any():
            continue
        eligible = active & (stock["amount"] >= 3e7)
        counts["symbols"] += 1
        counts["bars"] += int(active.sum())
        counts["rejected_bars_including_warmup"] += stock["rejected_bars"]
        counts["invalid_adjustment_references_including_warmup"] += stock["invalid_events"]
        rows.append({"symbol": stock["symbol"], "board": board, "status": stock["status"],
                     "first_scanned": stock["dates"][active][0],
                     "last_scanned": stock["dates"][active][-1], "bars": active.sum(),
                     "liquid_bars": eligible.sum(),
                     "known_cap_liquid_bars": (eligible & np.isfinite(stock["cap"])).sum(),
                     "known_holders_liquid_bars": (eligible & np.isfinite(stock["holders"])).sum(),
                     "proxy_st_liquid_bars": (eligible & stock["proxy"]).sum()})
        update_benchmark(stock, active, totals)
        masks, metrics = event_masks(result, stock, col, active)
        for name, mask in masks.items():
            frame = trade_details(stock, mask, metrics, calendar, name, v22=v22, v23=v23)
            if frame is not None:
                parts.append(frame)
    return rows, pd.concat(parts, ignore_index=True) if parts else None, counts, totals


def run(args):
    formulas_root = args.formulas_root or ROOT
    formula_paths = sorted((formulas_root / "formulas").glob("0[1-6]_*.txt"))
    index_paths = sorted((formulas_root / "index_timing").glob("0[12]_*.txt"))
    slots = [path.name[:2] for path in formula_paths]
    detected = "2.1" if "06" in slots else "2.3" if any(p.stem.endswith("V23") for p in formula_paths) else "2.2"
    version = args.version or detected
    expected_slots = ["01", "02", "03", "04", "05"] + (["06"] if version == "2.1" else [])
    if slots != expected_slots or len(index_paths) != 2:
        raise ValueError(f"Unexpected formula files for version {version}")
    args.output.mkdir(parents=True, exist_ok=True)
    db_uri = args.db.resolve().as_uri() + "?mode=ro"
    db = sqlite3.connect(db_uri, uri=True)
    db.execute("BEGIN")
    meta = dict(db.execute("SELECT key,value FROM meta"))
    last = int(meta["asof_date"])
    end = args.end or last
    if not WARMUP < args.start <= end <= last:
        raise ValueError(f"Expected {WARMUP} < start <= end <= {last}")
    calendar = market_calendar(db, end)
    if not len(calendar) or calendar[-1] != end:
        raise ValueError("The end date has to be a trading day")
    universe = db.execute(
        """SELECT symbol,code,name,board,active_status FROM stocks
           WHERE first_date<=? AND (last_date>=? OR last_date IS NULL)
           ORDER BY symbol""",
        (end, args.start),
    ).fetchall()
    if args.limit:
        universe = universe[:args.limit]
    rows, parts, counts, totals = [], [], Counter(), {}
    jobs = [
        (db_uri, universe[offset:offset + args.batch_size], calendar, args.start, end, formula_paths, version)
        for offset in range(0, len(universe), args.batch_size)
    ]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for i, (coverage, frame, batch_counts, batch_totals) in enumerate(pool.map(scan_batch, jobs), 1):
            rows.extend(coverage)
            if frame is not None:
                parts.append(frame)
            counts.update(batch_counts)
            for key, total in batch_totals.items():
                totals.setdefault(key, np.zeros_like(total))
                totals[key] += total
            print(f"Scanned {min(i * args.batch_size, len(universe))}/{len(universe)}", flush=True)
    events = pd.concat(parts, ignore_index=True)
    event_day = np.searchsorted(calendar, events["signal_date"])
    strategy = events["strategy"].str.split(":").str[0]
    scope = np.where(strategy.eq("XG1"), "SHSZ30",
                     np.where(strategy.isin(("XG2", "XG3")), "SHSZ50", "ALL30"))
    for h in HORIZONS:
        events[f"benchmark{h}"] = np.nan
        for label in ("ALL30", "SHSZ30", "SHSZ50"):
            valid = scope == label
            sums, samples = totals[label, h][:, event_day[valid]]
            events.loc[valid, f"benchmark{h}"] = np.divide(
                sums, samples, out=np.full(len(samples), np.nan), where=samples > 0
            )
    summary, confirms, paired = summarize(events)
    tables = {
        "events.csv.gz": events, "events_summary.csv": summary, "indicator_confirmation.csv": confirms,
        "exit_comparison.csv": paired, "universe.csv": pd.DataFrame(rows),
        "index_signals.csv": index_study(db, index_paths, args.start, end),
    }
    for filename, table in tables.items():
        table.to_csv(args.output / filename, index=False, encoding="utf-8-sig", float_format="%.9g")
    info = {
        "formula_version": version,
        "snapshot": last, "schema": meta["schema_version"], "start": args.start, "end": end,
        "exchange_trading_days": int((calendar >= args.start).sum()),
        "known_calendar_closures": [date for date in CALENDAR_CLOSURES if args.start <= date <= end],
        "stock_records": db.execute("SELECT count(*) FROM stocks").fetchone()[0],
        "stock_records_with_no_bars": db.execute(
            "SELECT count(*) FROM stocks WHERE first_date IS NULL"
        ).fetchone()[0],
        "formula_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                          for path in formula_paths + index_paths},
        "event_records": len(events), "numpy": np.__version__, "pandas": pd.__version__,
        **counts,
    }
    (args.output / "run.json").write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n",
                                          encoding="utf-8")
    print(json.dumps(info, ensure_ascii=False), flush=True)
    db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--version", choices=("2.1", "2.2", "2.3"), help="Override formula snapshot detection")
    parser.add_argument("--formulas-root", type=Path, help="Read a separate versioned formula snapshot")
    parser.add_argument("--start", type=int, default=20151201)
    parser.add_argument("--end", type=int)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--limit", type=int, help="Smoke test only: maximum number of stock symbols")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
