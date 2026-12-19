import argparse
import csv
from pathlib import Path
import sqlite3


def outcome(bars, days, tp):
    if not days:
        return '待开盘', '', None
    first = bars.get(days[0])
    if not first or first[3] >= first[6] * 1.095:
        return '未买入', '', None
    cost = first[0]
    for n, day in enumerate(days[1:], 2):
        if day not in bars:
            continue
        op, high, close, _, raw, low, prev = bars[day]
        if tp and n <= 3 and high * 100 >= cost * (100 + tp):
            return '止盈', day, 100 * (max(op / cost, 1 + tp / 100) - 1) - 0.1
        if n >= 3 and not (raw == low and raw <= prev * 0.905):
            return '到期' if n == 3 else '顺延', day, 100 * (close / cost - 1) - 0.1
    return '待退出', '', None


def simulate(db, root, asof):
    calendar = [d for d, in db.execute(
        'SELECT date FROM trading_calendar WHERE is_trading=1 AND date<=? ORDER BY date', (asof,))]
    if not calendar or calendar[-1] != asof or not db.execute(
            'SELECT 1 FROM daily_prices WHERE date=? LIMIT 1', (asof,)).fetchone():
        raise ValueError('截止日期无行情或非交易日')
    free_after = {0: 0, 10: 0}
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or not folder.name.isdigit() or len(folder.name) != 8:
            continue
        signal = int(folder.name)
        if signal > asof:
            continue
        files = list(folder.glob('*_主板日周双向上非ST_*只.csv'))
        if not files:
            continue
        if len(files) != 1:
            raise ValueError(f'{signal} 存在多份名单')
        with files[0].open(encoding='utf-8') as f:
            symbols = [row['symbol'] for row in csv.DictReader(f)]
        if not 0 < len(symbols) <= 50 or len(set(symbols)) != len(symbols):
            raise ValueError(f'{signal} 名单数量或唯一性异常')
        days = calendar[calendar.index(signal)+1:]
        quotes = {}
        for sym in symbols:
            rows = db.execute("""SELECT date,open_qfq,high_qfq,close_qfq,open_raw,close_raw,low_raw
                FROM daily_prices WHERE symbol=? AND date BETWEEN ? AND ? AND volume_shares>0
                ORDER BY date""", (sym, signal, asof)).fetchall()
            if not rows or rows[0][0] != signal:
                raise ValueError(f'{sym} 缺少信号日收盘价')
            quotes[sym] = {b[0]: (*b[1:], a[5]) for a,b in zip(rows,rows[1:])}
        for tp in free_after:
            live = bool(days and days[0] > free_after[tp])
            batch = {s: outcome(quotes[s], days, tp) for s in symbols}
            pending = any(v[0].startswith('待') for v in batch.values())
            pnl = sum(v[2] or 0 for v in batch.values()) / len(symbols)
            if live:
                free_after[tp] = asof if pending else max(v[1] or 0 for v in batch.values())
            for sym,(state,exit_day,net) in batch.items():
                yield dict(signal=signal, symbol=sym, take_profit=tp, included=int(live),
                           entry=days[0] if days and state!='未买入' else '', status=state,
                           exit=exit_day, net_pct=net, batch_net_pct=None if pending else pnl)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--asof', type=int, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    db = sqlite3.connect(args.db.resolve().as_uri()+'?mode=ro', uri=True)
    try:
        rows = list(simulate(db, args.root, args.asof))
    finally:
        db.close()
    if not rows:
        raise SystemExit('未找到已登记名单')
    with args.out.open('x', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == '__main__':
    main()
