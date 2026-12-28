import argparse
import csv
from decimal import Decimal, ROUND_HALF_UP
import math
from pathlib import Path
import sqlite3
import sys

_WEEKLY_DIR = Path(__file__).resolve().parents[2]
if str(_WEEKLY_DIR) not in sys.path:
    sys.path.insert(0, str(_WEEKLY_DIR))

from adjustment import causal_adjust, ex_rights_reference  # noqa: E402,F401
from market_calendar import load_trading_days  # noqa: E402

DEFAULT_COST = 0.1


def _dec(value):
    return Decimal(str(value))


def _round_half_up(value):
    return int(_dec(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def limit_price(ref_raw, up=True, *, st=False, is_st=None, limit_pct=None):
    """主板涨跌停价，单位与 ref_raw 相同，四舍五入到最小价位单位。

    默认主板非 ST 为 10%；``st=True``（或 ``is_st=True``）使用 5% 历史对照
    限价，也可用 ``limit_pct`` 显式传入比例（如 0.05 或 0.20）。
    """
    if is_st is not None:
        st = is_st
    if limit_pct is None:
        pct = Decimal("0.05") if st else Decimal("0.10")
    else:
        pct = Decimal(str(limit_pct))
    if not (Decimal("0") < pct < Decimal("1")):
        raise ValueError("limit_pct 必须在 (0, 1) 内")
    factor = Decimal("1") + pct if up else Decimal("1") - pct
    return int((_dec(ref_raw) * factor).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _missing_ref(ref):
    if ref is None:
        return True
    try:
        if not math.isfinite(float(ref)):
            return True
    except (TypeError, ValueError):
        return True
    return _dec(ref) <= 0


def _legacy_factor(up=True, st=False):
    if st:
        return Decimal("1.0475") if up else Decimal("0.9525")
    return Decimal("1.095") if up else Decimal("0.905")


def _limit_adj_from_bar(bar, up, *, legacy_limits=False, st=False, limit_pct=None):
    """Convert a raw daily price limit (cents) to the bar's adjusted basis.

    bars tuple: (open_adj, high_adj, close_adj, open_raw, close_raw, low_raw,
    ref_raw, low_adj).  The causal multiplier is constant within a bar, so
    ``limit_raw * close_adj / close_raw`` gives the limit on the adjusted
    price axis used for slippage/trigger comparisons.
    """
    if len(bar) < 7:
        return None
    ref = bar[6]
    if _missing_ref(ref) or not bar[4] or float(bar[4]) <= 0:
        return None
    close_raw = _dec(bar[4])
    close_adj = _dec(bar[2])
    if legacy_limits:
        lim_raw = _dec(ref) * _legacy_factor(up, st)
    else:
        lim_raw = _dec(limit_price(ref, up=up, st=st, limit_pct=limit_pct))
    return lim_raw * close_adj / close_raw


def _raw_limit_price(bar, up, *, legacy_limits=False, st=False, limit_pct=None):
    if len(bar) < 7:
        return None
    ref = bar[6]
    if _missing_ref(ref):
        return None
    if legacy_limits:
        return _dec(ref) * _legacy_factor(up, st)
    return _dec(limit_price(ref, up=up, st=st, limit_pct=limit_pct))


def outcome(bars, days, tp, *, cost=DEFAULT_COST, slippage=0.0, legacy_limits=False,
            st=False, is_st=None, limit_pct=None):
    """单只股票在给定交易日序列上的三日纸面模拟结果。

    bars 每行 8 元组：(open_adj, high_adj, close_adj, open_raw, close_raw,
    low_raw, ref_raw, low_adj)。前四项复权价用于收益与止盈触发，原始价与
    ref_raw 专用于涨跌停判定。滑点只影响买卖成交价，不抬高止盈触发阈值。
    legacy_limits=True 用于复现旧版 9.5%/9.05% 近似口径（ST 为 4.75% 近似）。

    R6: 滑点成交价钳制在当日法定涨跌停内；一字跌停封死（high=low=close 且
    close<=跌停价）或缺少参考价时禁止止盈成交并按跌停顺延；止盈成交基价
    限制在当日 [low, high] 区间内。
    """
    if is_st is not None:
        st = is_st
    if not days:
        return "待开盘", "", None
    first = bars.get(days[0])
    if not first:
        return "未买入", "", None
    open_adj = first[0]
    try:
        open_value = float(open_adj)
    except (TypeError, ValueError) as exc:
        raise ValueError("入场价无效") from exc
    if not math.isfinite(open_value) or open_value <= 0:
        raise ValueError(f"非正入场价: {open_adj}")
    ref0 = first[6] if len(first) > 6 else None
    if _missing_ref(ref0):
        return "未买入", "", None
    if legacy_limits:
        unfilled = _dec(first[3]) >= _dec(ref0) * _legacy_factor(True, st)
    else:
        unfilled = _dec(first[3]) >= limit_price(ref0, up=True, st=st, limit_pct=limit_pct)
    if unfilled:
        return "未买入", "", None

    slip = _dec(slippage)
    fee = _dec(cost)
    entry_base = _dec(open_adj)
    lim_up_adj = _limit_adj_from_bar(first, True, legacy_limits=legacy_limits,
                                     st=st, limit_pct=limit_pct)
    entry = entry_base * (1 + slip)
    if lim_up_adj is not None and entry_base <= lim_up_adj and entry > lim_up_adj:
        entry = lim_up_adj
    trigger_base = _dec(open_adj)
    for n, day in enumerate(days[1:], 2):
        if day not in bars:
            continue
        bar = bars[day]
        op, high, close, open_raw, close_raw, low_raw, ref = bar[:7]
        low_adj = bar[7] if len(bar) > 7 else low_raw
        lim_dn_raw = _raw_limit_price(bar, False, legacy_limits=legacy_limits,
                                      st=st, limit_pct=limit_pct)
        lim_dn_adj = _limit_adj_from_bar(bar, False, legacy_limits=legacy_limits,
                                         st=st, limit_pct=limit_pct)
        sealed = bool(_missing_ref(ref))
        if not sealed and lim_dn_raw is not None:
            sealed = (_dec(high) == _dec(close) == _dec(low_adj)
                      and _dec(close_raw) <= lim_dn_raw)
        if tp and n <= 3:
            target = trigger_base * (Decimal(100 + tp) / 100)
            if _dec(high) >= target:
                if sealed:
                    # R6-A2: sealed limit-down session cannot sell; defer.
                    pass
                else:
                    sell_base = max(_dec(op), target)
                    sell_base = min(max(sell_base, _dec(low_adj)), _dec(high))
                    sell = sell_base * (1 - slip)
                    if lim_dn_adj is not None and sell_base >= lim_dn_adj and sell < lim_dn_adj:
                        sell = lim_dn_adj
                    return "止盈", day, float(Decimal(100) * (sell / entry - 1) - fee)
        if n >= 3:
            if _missing_ref(ref):
                deferred = True
            elif legacy_limits:
                deferred = (_dec(close_raw) == _dec(low_raw)
                            and _dec(close_raw) <= _dec(ref) * _legacy_factor(False, st))
            else:
                deferred = (_dec(close_raw) == _dec(low_raw)
                            and _dec(close_raw) <= limit_price(ref, up=False, st=st, limit_pct=limit_pct))
            if not deferred:
                sell = _dec(close) * (1 - slip)
                if lim_dn_adj is not None and _dec(close) >= lim_dn_adj and sell < lim_dn_adj:
                    sell = lim_dn_adj
                return ("到期" if n == 3 else "顺延"), day, float(Decimal(100) * (sell / entry - 1) - fee)
    return "待退出", "", None


def load_quotes(db, symbol, signal, asof):
    """读取信号日至截止日的有效日线，并按原始价+除权事件生成因果乘法复权价。

    返回字典仅包含信号日之后的交易日；每项为
    ``(open_adj, high_adj, close_adj, open_raw, close_raw, low_raw, ref_raw, low_adj)``。
    原始价与 ``ref_raw`` 为分，复权价为分制浮点。
    """
    columns = {row[1] for row in db.execute("PRAGMA table_info(daily_prices)")}
    has_high_raw = "high_raw" in columns
    high_expr = "high_raw" if has_high_raw else "high_qfq"
    rows = db.execute(f"""SELECT date,open_raw,{high_expr},low_raw,close_raw,volume_shares
        FROM daily_prices WHERE symbol=? AND date BETWEEN ? AND ? AND volume_shares>0
        ORDER BY date""", (symbol, signal, asof)).fetchall()
    if not rows or rows[0][0] != signal:
        raise ValueError(f"{symbol} 缺少信号日收盘价")
    try:
        events = db.execute("""SELECT date,m_factor,c_amount FROM adjust_events
            WHERE symbol=? AND date>? AND date<=? ORDER BY date,seq""",
            (symbol, signal, asof)).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            raise ValueError("缺少 adjust_events 表，无法计算除权参考价") from exc
        raise
    dates = [r[0] for r in rows]
    adj = causal_adjust(
        dates,
        [r[1] for r in rows], [r[2] for r in rows],
        [r[3] for r in rows], [r[4] for r in rows],
        [tuple(e) for e in events],
    )
    quotes = {}
    for i in range(1, len(rows)):
        cur = rows[i]
        # 前 7 项保持 outcome 使用的字段顺序，第 8 项为前复权最低价供报告层使用。
        quotes[cur[0]] = (adj["open_adj"][i], adj["high_adj"][i], adj["close_adj"][i],
                          cur[1], cur[4], cur[3], adj["ref_raw"][i], adj["low_adj"][i])
    return quotes


def lists_from_root(root, asof):
    lists = []
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or not folder.name.isdigit() or len(folder.name) != 8:
            continue
        signal = int(folder.name)
        if signal > asof:
            continue
        files = list(folder.glob("*_主板日周双向上非ST_*只.csv"))
        if not files:
            continue
        if len(files) != 1:
            raise ValueError(f"{signal} 存在多份名单")
        with files[0].open(encoding="utf-8") as f:
            symbols = [row["symbol"] for row in csv.DictReader(f)]
        lists.append((signal, symbols))
    return lists


def simulate_lists(db, lists, asof, *, cost=DEFAULT_COST, slippage=0.0,
                   legacy_limits=False, st=False, is_st=None, st_symbols=None, limit_pct=None):
    if is_st is not None:
        st = is_st
    calendar = load_trading_days(db, end=asof, context="simulate.simulate_lists")
    if not calendar or calendar[-1] != asof or not db.execute(
            "SELECT 1 FROM daily_prices WHERE date=? LIMIT 1", (asof,)).fetchone():
        raise ValueError("截止日期无行情或非交易日")
    st_set = {str(s) for s in (st_symbols or ())}
    free_after = {0: 0, 10: 0}
    for signal, symbols in sorted(lists, key=lambda item: item[0]):
        if signal > asof:
            continue
        if not 0 < len(symbols) <= 50 or len(set(symbols)) != len(symbols):
            raise ValueError(f"{signal} 名单数量或唯一性异常")
        try:
            start = calendar.index(signal)
        except ValueError as exc:
            raise ValueError(f"{signal} 不是截至 {asof} 的交易日") from exc
        days = calendar[start + 1:]
        quotes = {sym: load_quotes(db, sym, signal, asof) for sym in symbols}
        for tp in free_after:
            live = bool(days and days[0] > free_after[tp])
            batch = {s: outcome(quotes[s], days, tp, cost=cost, slippage=slippage,
                                legacy_limits=legacy_limits,
                                st=(st or s in st_set), limit_pct=limit_pct)
                     for s in symbols}
            pending = any(v[0].startswith("待") for v in batch.values())
            pnl = sum(v[2] or 0 for v in batch.values()) / len(symbols)
            if live:
                exits = [v[1] for v in batch.values() if v[1]]
                free_after[tp] = asof if pending else max(exits, default=0)
            for sym, (state, exit_day, net) in batch.items():
                yield dict(signal=signal, symbol=sym, take_profit=tp, included=int(live),
                           entry=days[0] if days and state != "未买入" else "", status=state,
                           exit=exit_day, net_pct=net, batch_net_pct=None if pending else pnl)


def simulate(db, root, asof, **kwargs):
    yield from simulate_lists(db, lists_from_root(root, asof), asof, **kwargs)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--asof", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cost", type=float, default=DEFAULT_COST, help="每笔成本，百分点")
    parser.add_argument("--slippage-bps", type=float, default=0.0, help="单边滑点，基点")
    parser.add_argument("--legacy-limits", action="store_true", help="使用旧版 9.5%/9.05% 近似阈值")
    parser.add_argument("--st-symbols", default="", help="逗号分隔的历史已知 ST 标的")
    parser.add_argument("--st-limit-pct", type=float, default=None, help="显式历史限价比例，如 0.05")
    args = parser.parse_args()
    st_symbols = {s.strip() for s in args.st_symbols.split(",") if s.strip()}
    db = sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
    db.execute("PRAGMA query_only=ON")
    try:
        rows = list(simulate(db, args.root, args.asof, cost=args.cost,
                             slippage=args.slippage_bps / 10000, legacy_limits=args.legacy_limits,
                             st_symbols=st_symbols, limit_pct=args.st_limit_pct))
    finally:
        db.close()
    if not rows:
        raise SystemExit("未找到已登记名单")
    with args.out.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
