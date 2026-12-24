import argparse
import csv
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import sqlite3

DEFAULT_COST = 0.1


def _dec(value):
    return Decimal(str(value))


def _round_half_up(value):
    return int(_dec(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def limit_price(ref_raw, up=True):
    """主板非 ST 10% 涨跌停价，单位与 ref_raw 相同，四舍五入到最小价位单位。"""
    factor = Decimal("1.1") if up else Decimal("0.9")
    return int((_dec(ref_raw) * factor).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def ex_rights_reference(prev_close_raw, events):
    """按除权除息事件把上一有效收盘价换算为参考价（价格单位为分）。

    events 为 (m_factor, c_amount) 序列：m_factor 为送转/配股比例，c_amount 为
    每股现金红利（元，配股为负），与 adjust_events 口径一致。
    """
    price = _dec(prev_close_raw)
    for factor, cash in events:
        f = Decimal(str(round(float(factor), 6)))
        if f <= 0:
            raise ValueError("m_factor 必须为正数")
        price = (price - Decimal(str(cash)) * 100) / f
        price = price.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        if price <= 0:
            raise ValueError("除权参考价非正")
    return int(price)


def _missing_ref(ref):
    return ref is None or _dec(ref) <= 0


def outcome(bars, days, tp, *, cost=DEFAULT_COST, slippage=0.0, legacy_limits=False):
    """单只股票在给定交易日序列上的三日纸面模拟结果。

    bars 每行 7 元组：(open_qfq, high_qfq, close_qfq, open_raw, close_raw,
    low_raw, ref_raw)。ref_raw 为前交易参考价（原始价单位），已按除权事件换算。
    返回 (状态, 退出日, 单笔净收益百分数)。缺参考价时买入按未成交、退出按无法确认
    跌停而顺延。legacy_limits=True 用于复现旧版 9.5%/1.095/0.905 近似口径。
    """
    if not days:
        return "待开盘", "", None
    first = bars.get(days[0])
    if not first:
        return "未买入", "", None
    ref0 = first[6] if len(first) > 6 else None
    if _missing_ref(ref0):
        return "未买入", "", None
    if legacy_limits:
        unfilled = _dec(first[3]) >= _dec(ref0) * Decimal("1.095")
    else:
        unfilled = _dec(first[3]) >= limit_price(ref0, up=True)
    if unfilled:
        return "未买入", "", None

    slip = _dec(slippage)
    fee = _dec(cost)
    entry = _dec(first[0]) * (1 + slip)
    for n, day in enumerate(days[1:], 2):
        if day not in bars:
            continue
        op, high, close, open_raw, close_raw, low_raw, ref = bars[day][:7]
        if tp and n <= 3:
            target = entry * (Decimal(100 + tp) / 100)
            if _dec(high) >= target:
                sell = max(_dec(op), target) * (1 - slip)
                return "止盈", day, float(Decimal(100) * (sell / entry - 1) - fee)
        if n >= 3:
            if _missing_ref(ref):
                deferred = True
            elif legacy_limits:
                deferred = (_dec(close_raw) == _dec(low_raw)
                            and _dec(close_raw) <= _dec(ref) * Decimal("0.905"))
            else:
                deferred = (_dec(close_raw) == _dec(low_raw)
                            and _dec(close_raw) <= limit_price(ref, up=False))
            if not deferred:
                sell = _dec(close) * (1 - slip)
                return ("到期" if n == 3 else "顺延"), day, float(Decimal(100) * (sell / entry - 1) - fee)
    return "待退出", "", None


def load_quotes(db, symbol, signal, asof):
    """读取信号日至截止日的有效日线并拼出除权调整后的前交易参考价。"""
    rows = db.execute("""SELECT date,open_qfq,high_qfq,close_qfq,open_raw,close_raw,low_raw,low_qfq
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
    quotes = {}
    prev = rows[0]
    ev_i = 0
    for cur in rows[1:]:
        applied = []
        while ev_i < len(events) and events[ev_i][0] <= cur[0]:
            applied.append((events[ev_i][1], events[ev_i][2]))
            ev_i += 1
        ref = ex_rights_reference(prev[5], applied) if applied else prev[5]
        # 前 7 项保持 outcome 使用的字段顺序，第 8 项为前复权最低价供报告层使用。
        quotes[cur[0]] = (cur[1], cur[2], cur[3], cur[4], cur[5], cur[6], ref, cur[7])
        prev = cur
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


def simulate_lists(db, lists, asof, *, cost=DEFAULT_COST, slippage=0.0, legacy_limits=False):
    calendar = [d for d, in db.execute(
        "SELECT date FROM trading_calendar WHERE is_trading=1 AND date<=? ORDER BY date", (asof,))]
    if not calendar or calendar[-1] != asof or not db.execute(
            "SELECT 1 FROM daily_prices WHERE date=? LIMIT 1", (asof,)).fetchone():
        raise ValueError("截止日期无行情或非交易日")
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
                                legacy_limits=legacy_limits) for s in symbols}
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
    args = parser.parse_args()
    db = sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        rows = list(simulate(db, args.root, args.asof, cost=args.cost,
                             slippage=args.slippage_bps / 10000, legacy_limits=args.legacy_limits))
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
