import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import strategy
from simulate import ex_rights_reference, limit_price, outcome, simulate


def bar(o, h, c, oraw=None, craw=None, lraw=None, ref=None):
    return (o, h, c, o if oraw is None else oraw, c if craw is None else craw,
            c if lraw is None else lraw, o if ref is None else ref)


def make_db(days, rows, events=(), with_events=True):
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE trading_calendar(date INTEGER PRIMARY KEY, is_trading INTEGER)")
    con.executemany("INSERT INTO trading_calendar VALUES(?,1)", [(d,) for d in days])
    con.execute("""CREATE TABLE daily_prices(symbol TEXT, date INTEGER,
        open_qfq INTEGER, high_qfq INTEGER, close_qfq INTEGER,
        open_raw INTEGER, close_raw INTEGER, low_raw INTEGER, low_qfq INTEGER, volume_shares INTEGER)""")
    for sym, date, o, h, l, c in rows:
        con.execute("""INSERT INTO daily_prices
            (symbol,date,open_qfq,high_qfq,close_qfq,open_raw,close_raw,low_raw,low_qfq,volume_shares)
            VALUES(?,?,?,?,?,?,?,?,?,1000)""", (sym, date, o, h, c, o, c, l, l))
    if with_events:
        con.execute("""CREATE TABLE adjust_events(symbol TEXT, date INTEGER, source TEXT,
            seq INTEGER, m_factor REAL, c_amount REAL)""")
        con.executemany("INSERT INTO adjust_events VALUES(?,?,?,0,?,?)",
                        [(s, d, "test", f, c) for s, d, f, c in events])
    return con


def make_root(tmp, signals):
    root = Path(tmp) / "root"
    for sig, syms in signals.items():
        folder = root / str(sig)
        folder.mkdir(parents=True, exist_ok=True)
        lines = ["rank,symbol"] + [f"{i},{s}" for i, s in enumerate(syms, 1)]
        (folder / f"{sig}_主板日周双向上非ST_{len(syms)}只.csv").write_text(
            "\n".join(lines) + "\n", encoding="utf-8")
    return root


def _weekdays_ending(end, count):
    days = []
    cur = date(int(str(end)[:4]), int(str(end)[4:6]), int(str(end)[6:8]))
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(int(cur.strftime("%Y%m%d")))
        cur -= timedelta(days=1)
    return sorted(days)


def make_full_db(rows, events=(), extra_stock=None, financials=None, capitals=None):
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE trading_calendar(date INTEGER PRIMARY KEY, is_trading INTEGER)")
    con.execute("""CREATE TABLE daily_prices(symbol TEXT, date INTEGER,
        open_raw INTEGER, high_raw INTEGER, low_raw INTEGER, close_raw INTEGER,
        open_qfq INTEGER, high_qfq INTEGER, low_qfq INTEGER, close_qfq INTEGER,
        volume_shares INTEGER, amount_yuan REAL)""")
    con.execute("""CREATE TABLE adjust_events(symbol TEXT, date INTEGER, source TEXT,
        seq INTEGER, m_factor REAL, c_amount REAL)""")
    con.execute("CREATE TABLE stocks(symbol TEXT, code TEXT, name TEXT, board TEXT, active_status TEXT)")
    con.execute("CREATE TABLE share_capital(symbol TEXT, date INTEGER, float_a_shares INTEGER)")
    con.execute("CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER, f314 REAL, f242 REAL)")
    days = sorted({r[1] for r in rows})
    con.executemany("INSERT INTO trading_calendar VALUES(?,1)", [(d,) for d in days])
    for sym, d, o, h, l, c in rows:
        # Deliberately poisoned affine qfq columns: the causal loader must ignore them.
        con.execute("""INSERT INTO daily_prices VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (sym, d, o, h, l, c, -1, -1, -1, -1, 1000, 100_000_000.0))
    for ev in events:
        if len(ev) == 5:
            sym, d, factor, cash, seq = ev
        else:
            sym, d, factor, cash = ev
            seq = 0
        con.execute("INSERT INTO adjust_events VALUES(?,?, 'test', ?, ?, ?)",
                    (sym, d, seq, factor, cash))
    if extra_stock:
        con.execute("INSERT INTO stocks VALUES(?,?,?,?,?)", extra_stock)
    for cap in (capitals or []):
        con.execute("INSERT INTO share_capital VALUES(?,?,?)", cap)
    for fin in (financials or []):
        con.execute("INSERT INTO financials VALUES(?,?,?,?,?)", fin)
    con.commit()
    return con


def copy_prefix(con, asof):
    clone = sqlite3.connect(":memory:")
    clone.executescript("""
        CREATE TABLE trading_calendar(date INTEGER PRIMARY KEY, is_trading INTEGER);
        CREATE TABLE daily_prices(symbol TEXT, date INTEGER, open_raw INTEGER, high_raw INTEGER,
            low_raw INTEGER, close_raw INTEGER, open_qfq INTEGER, high_qfq INTEGER,
            low_qfq INTEGER, close_qfq INTEGER, volume_shares INTEGER, amount_yuan REAL);
        CREATE TABLE adjust_events(symbol TEXT, date INTEGER, source TEXT, seq INTEGER,
            m_factor REAL, c_amount REAL);
    """)
    clone.executemany("INSERT INTO trading_calendar VALUES(?,1)",
                      con.execute("SELECT date FROM trading_calendar WHERE date<=? ORDER BY date", (asof,)).fetchall())
    clone.executemany("INSERT INTO daily_prices VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      con.execute("SELECT * FROM daily_prices WHERE date<=? ORDER BY symbol,date", (asof,)).fetchall())
    clone.executemany("INSERT INTO adjust_events VALUES(?,?,?,?,?,?)",
                      con.execute("SELECT * FROM adjust_events WHERE date<=? ORDER BY symbol,date,seq", (asof,)).fetchall())
    clone.commit()
    return clone


class _FakeChan:
    def analyze(self, bars, tf):
        n = len(bars)
        return dict(trend="盘整", active_pos="中枢上方", active_zs=None, bis=[], segs=[], zs=[],
                    zs_seg=[], bp=[], dif=[0.0] * n, dea=[0.0] * n, hist=[0.0] * n)


class StrategyTest(unittest.TestCase):
    def test_cutoff(self):
        self.assertEqual(strategy.cutoff_date(20240229), '20220228')

    def test_two_limits(self):
        rows = [dict(date=i, cr=p, hr=p) for i, p in enumerate([1000, 1100, 1210])]
        self.assertTrue(strategy.limit_runs(rows))
        rows[-1]['hr'] += 1
        self.assertFalse(strategy.limit_runs(rows))

    def test_limit_runs_rounding_and_ex_rights(self):
        # 9.6% 与 9.94% 收盘等于最高但都不在四舍五入涨停价，不作为涨停。
        rows = [dict(date=i, cr=p, hr=p) for i, p in enumerate([1000, 1096, 1205])]
        self.assertFalse(strategy.limit_runs(rows))
        # 除权日参考价 11.24，涨停价 12.36；旧原始口径仅 +8.04% 会漏判。
        rows = [dict(date=i, cr=p, hr=p) for i, p in enumerate([1144, 1236, 1360])]
        self.assertFalse(strategy.limit_runs(rows))
        self.assertTrue(strategy.limit_runs(rows, events=[(1, 1.0, 0.2)]))

    def test_limit_runs_same_day_event_order(self):
        rows = [dict(date=i, cr=p, hr=p) for i, p in enumerate([1200, 1050, 1155])]
        self.assertFalse(strategy.limit_runs(rows, events=[(1, 1.0, 0.5), (1, 1.2, 0.0)]))
        self.assertTrue(strategy.limit_runs(rows, events=[(1, 1.2, 0.0), (1, 1.0, 0.5)]))

    def test_latest_holder_respects_announcement_date(self):
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER, f314 REAL, f242 REAL)")
        con.executemany("INSERT INTO financials VALUES(?,?,?,?,?)", [
            ("a", 20250930, 20251031, 251102, 80000),
            ("a", 20260331, 20260430, 260528, 50000),
            ("b", 20251231, 20260430, 991231, 60000),
        ])
        self.assertEqual(strategy.latest_holder(con, "a", 20260501)[0], 80000)
        self.assertEqual(strategy.latest_holder(con, "a", 20260528)[0], 50000)
        self.assertEqual(strategy.latest_holder(con, "a", 20251031), None)
        self.assertEqual(strategy.latest_holder(con, "b", 20260501)[0], 60000)

    def test_branches(self):
        chan = dict(trend='盘整', active_pos='中枢上方')
        d = dict(chan=chan, wave=dict(status='impulse_abc', main=dict(up=True, end_date=20240102)))
        self.assertTrue(strategy.is_A(d, d, '20240102'))
        self.assertFalse(strategy.is_A(d, d, '20240103'))
        self.assertTrue(strategy.is_B(d, d, dict(ok=True)))
        chan['active_pos'] = '中枢下方'
        self.assertFalse(strategy.is_B(d, d, dict(ok=True)))

    def test_limit_runs_detects_first_window_bar(self):
        prices = [1000] * 182
        prices[2], prices[3] = 1100, 1210
        rows = [dict(date=i, cr=p, hr=p) for i, p in enumerate(prices)]
        self.assertEqual(strategy.limit_runs(rows), [[(2, 10.0), (3, 10.0)]])

    def test_is_B_none_trend(self):
        d = dict(chan=dict(trend=None, active_pos="中枢上方"))
        w = dict(chan=dict(trend=None, active_pos="中枢上方"))
        self.assertTrue(strategy.is_B(d, w, dict(ok=True)))

    def test_latest_holder_parses_1999_f314_and_unknown_sentinels(self):
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER, f314 REAL, f242 REAL)")
        con.executemany("INSERT INTO financials VALUES(?,?,?,?,?)", [
            ("a", 19981231, 19990430, 990428, 70000),
            ("b", 20251231, 20260430, 991231, 60000),
            ("c", 20251231, 20260430, 0, 50000),
        ])
        self.assertEqual(strategy.latest_holder(con, "a", 19990501)[0], 70000)
        self.assertEqual(strategy.latest_holder(con, "b", 20260501)[0], 60000)
        self.assertEqual(strategy.latest_holder(con, "c", 20260501)[0], 50000)

    def test_margin_dates(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root) / 'snap.csv'
            p.write_text('date,symbol\n20250103,sh600000\n20250102,sz000001\n', encoding='utf-8')
            with self.assertRaises(ValueError):
                strategy.margin_set(p, 20250103)

    def test_exit(self):
        p = {1: (100, 120, 108, 100, 108, 99, 100), 2: (112, 115, 111, 112, 111, 110, 108),
             3: (108, 108, 100, 108, 100, 100, 111), 4: (102, 104, 101, 102, 101, 99, 100)}
        self.assertEqual(outcome(p, [1], 10)[0], '待退出')
        self.assertAlmostEqual(outcome(p, [1, 2], 10)[2], 11.9)
        self.assertEqual(outcome(p, [1, 2, 3], 0)[0], '待退出')
        self.assertEqual(outcome(p, [1, 2, 3, 4], 0)[:2], ('顺延', 4))
        self.assertEqual(outcome({}, [1], 0)[0], '未买入')
        self.assertEqual(outcome({}, [], 0)[0], '待开盘')


class CausalAdjustmentIntegrationTests(unittest.TestCase):
    def test_simulate_uses_raw_plus_events_and_is_future_dividend_invariant(self):
        days = [20261218, 20261221, 20261222, 20261223, 20261224, 20261225]
        rows = [
            ("sz000001", 20261218, 2000, 2000, 2000, 2000),
            ("sz000001", 20261221, 2000, 2050, 1980, 2100),
            ("sz000001", 20261222, 1100, 1150, 1080, 1100),  # 10送10 ex-date
            ("sz000001", 20261223, 1100, 1150, 1090, 1100),
            ("sz000001", 20261224, 1110, 1120, 1100, 1110),
            ("sz000001", 20261225, 1110, 1120, 1100, 1110),
        ]
        # The last event is after asof and would make the affine reference negative.
        events = [("sz000001", 20261222, 2.0, 0.0, 0), ("sz000001", 20261225, 1.0, 50.0, 0)]
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, {20261218: ["sz000001"]})
            con = make_full_db(rows, events)
            got = list(simulate(con, root, 20261224))
            self.assertEqual(len(got), 2)
            base = [r for r in got if r["take_profit"] == 0][0]
            self.assertEqual(base["status"], "到期")
            self.assertAlmostEqual(base["net_pct"], (2200 / 2000 - 1) * 100 - 0.1, places=9)
            prefix = copy_prefix(con, 20261224)
            got_prefix = list(simulate(prefix, root, 20261224))
            self.assertEqual(got, got_prefix)
            con.close(); prefix.close()

    def test_candidates_uses_causal_adjustment_and_prefix_invariance(self):
        end = 20261225
        days = _weekdays_ending(end, 320)
        rows = []
        for i, d in enumerate(days):
            close = 1000 + (i % 5)
            rows.append(("sh600000", d, close, close + 5, close - 5, close))
        future = []
        for d in _weekdays_ending(20270108, 12)[-5:]:
            future.append(("sh600000", d, 500, 505, 495, 500))
        events = [("sh600000", 20261228, 2.0, 50.0, 0)]
        full = make_full_db(rows + future, events, extra_stock=("sh600000", "600000", "测试", "SH_MAIN", "active"),
                            capitals=[("sh600000", 20261225, 50_000_000)],
                            financials=[("sh600000", 20251231, 20260430, 260428.0, 50000.0)])
        prefix = copy_prefix(full, end)
        for drop in ("stocks", "share_capital", "financials"):
            full.execute(f"DELETE FROM {drop}")
        full.execute("INSERT INTO stocks VALUES('sh600000','600000','测试','SH_MAIN','active')")
        full.execute("INSERT INTO share_capital VALUES('sh600000',20261225,50000000)")
        full.execute("INSERT INTO financials VALUES('sh600000',20251231,20260430,260428.0,50000.0)")
        prefix.execute("CREATE TABLE stocks(symbol TEXT, code TEXT, name TEXT, board TEXT, active_status TEXT)")
        prefix.execute("CREATE TABLE share_capital(symbol TEXT, date INTEGER, float_a_shares INTEGER)")
        prefix.execute("CREATE TABLE financials(symbol TEXT, report_date INTEGER, avail_date INTEGER, f314 REAL, f242 REAL)")
        prefix.execute("INSERT INTO stocks VALUES('sh600000','600000','测试','SH_MAIN','active')")
        prefix.execute("INSERT INTO share_capital VALUES('sh600000',20261225,50000000)")
        prefix.execute("INSERT INTO financials VALUES('sh600000',20251231,20260430,260428.0,50000.0)")
        full.row_factory = sqlite3.Row
        prefix.row_factory = sqlite3.Row
        wave = dict(status="impulse_abc", main=dict(up=True, end_date=str(end)))
        with mock.patch.object(strategy.sw, "strict_wave", return_value=wave):
            got_full = list(strategy.candidates(full, end, {"sh600000"}, _FakeChan()))
            got_prefix = list(strategy.candidates(prefix, end, {"sh600000"}, _FakeChan()))
        self.assertEqual(len(got_full), 1)
        self.assertEqual(got_full, got_prefix)
        self.assertAlmostEqual(got_full[0]["close"], 10.04, places=2)
        full.close(); prefix.close()


class SimulationBoundaryTests(unittest.TestCase):
    def test_limit_price_rounding_half_up(self):
        self.assertEqual(limit_price(1000, True), 1100)
        self.assertEqual(limit_price(1005, True), 1106)
        self.assertEqual(limit_price(1155, True), 1271)
        self.assertEqual(limit_price(1000, False), 900)
        self.assertEqual(limit_price(1005, False), 905)

    def test_entry_open_limit_up_exact_and_legacy(self):
        p = {1: bar(1100, 1100, 1100, oraw=1270, craw=1270, lraw=1270, ref=1155),
             2: bar(1100, 1100, 1100, oraw=1270, craw=1270, lraw=1270, ref=1270),
             3: bar(1100, 1100, 1100, oraw=1270, craw=1270, lraw=1270, ref=1270)}
        self.assertEqual(outcome(p, [1, 2, 3], 0)[0], '到期')
        p[1] = bar(1101, 1101, 1101, oraw=1271, craw=1271, lraw=1271, ref=1155)
        self.assertEqual(outcome(p, [1, 2, 3], 0)[0], '未买入')
        # 10.96% 开盘低于 11.00 涨停价：精确口径可买，旧 9.5% 近似判未买入。
        p = {1: bar(1096, 1096, 1096, oraw=1096, craw=1096, lraw=1096, ref=1000),
             2: bar(1096, 1096, 1096, oraw=1096, craw=1096, lraw=1096, ref=1096),
             3: bar(1096, 1096, 1096, oraw=1096, craw=1096, lraw=1096, ref=1096)}
        self.assertEqual(outcome(p, [1, 2, 3], 0)[0], '到期')
        self.assertEqual(outcome(p, [1, 2, 3], 0, legacy_limits=True)[0], '未买入')

    def test_t_plus_one_and_exact_take_profit(self):
        p = {1: bar(100, 130, 105, oraw=100, craw=105, lraw=99, ref=100),
             2: bar(105, 105, 104, oraw=105, craw=104, lraw=103, ref=105),
             3: bar(104, 104, 104, oraw=104, craw=104, lraw=103, ref=104)}
        state, day, net = outcome(p, [1, 2, 3], 10)
        self.assertEqual((state, day), ('到期', 3))
        self.assertAlmostEqual(net, 3.9)
        # 4.40 元买入、次日最高 4.84 元恰好 +10%，浮点与整数分都须触发止盈。
        for o, h, c in ((4.40, 4.84, 4.60), (440, 484, 460)):
            p = {1: bar(o, o, o, oraw=440, craw=440, lraw=440, ref=440),
                 2: bar(o, h, c, oraw=440, craw=460, lraw=440, ref=440),
                 3: bar(c, c, c, oraw=460, craw=450, lraw=450, ref=460)}
            state, day, net = outcome(p, [1, 2, 3], 10)
            self.assertEqual((state, day), ('止盈', 2))
            self.assertAlmostEqual(net, 9.9)

    def test_ex_rights_reference_and_limits(self):
        self.assertEqual(ex_rights_reference(2711, [(1.42, 0.0)]), 1909)
        self.assertEqual(ex_rights_reference(523, [(1.4, -1.344)]), 470)
        self.assertEqual(ex_rights_reference(2000, [(1.0, 0.5)]), 1950)
        self.assertEqual(ex_rights_reference(2000, [(2.0, 0.0)]), 1000)
        # 10 送 10 后参考价 10.00，11.00 为涨停价，开盘 11.00 不可买。
        p = {1: bar(1100, 1100, 1100, oraw=1100, craw=1100, lraw=1100, ref=1000),
             2: bar(1100, 1100, 1100, oraw=1100, craw=1100, lraw=1100, ref=1100),
             3: bar(1100, 1100, 1100, oraw=1100, craw=1100, lraw=1100, ref=1100)}
        self.assertEqual(outcome(p, [1, 2, 3], 0)[0], '未买入')
        p[1] = bar(1099, 1099, 1099, oraw=1099, craw=1099, lraw=1099, ref=1000)
        self.assertEqual(outcome(p, [1, 2, 3], 0)[0], '到期')
        # 除权日收最低但未到精确跌停价 9.00，可到期卖出；旧 9.5% 近似会误判顺延。
        p = {1: bar(100, 100, 100, oraw=100, craw=100, lraw=100, ref=100),
             2: bar(100, 100, 100, oraw=100, craw=100, lraw=100, ref=100),
             3: bar(90.1, 90.1, 90.1, oraw=901, craw=901, lraw=901, ref=1000)}
        self.assertEqual(outcome(p, [1, 2, 3], 0)[0], '到期')
        self.assertEqual(outcome(p, [1, 2, 3], 0, legacy_limits=True)[0], '待退出')
        p[3] = bar(90, 90, 90, oraw=900, craw=900, lraw=900, ref=1000)
        self.assertEqual(outcome(p, [1, 2, 3], 0)[0], '待退出')
        p[4] = bar(95, 96, 95, oraw=95, craw=95, lraw=94, ref=900)
        self.assertEqual(outcome(p, [1, 2, 3, 4], 0)[:2], ('顺延', 4))

    def test_ex_rights_end_to_end_simulate(self):
        days = [20261218, 20261221, 20261222, 20261223]
        rows = [("sz000001", 20261218, 2000, 2000, 2000, 2000),
                ("sz000001", 20261221, 1100, 1100, 1100, 1100),
                ("sz000001", 20261222, 1150, 1150, 1150, 1150),
                ("sz000001", 20261223, 1200, 1200, 1200, 1200)]
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, {20261218: ["sz000001"]})
            con = make_db(days, rows, events=[("sz000001", 20261221, 2.0, 0.0)])
            got = list(simulate(con, root, 20261223))
            self.assertEqual(got[0]["status"], "未买入")
            con.close()
            con = make_db(days, rows, events=[])
            got = list(simulate(con, root, 20261223))
            self.assertEqual(got[0]["status"], "到期")
            self.assertAlmostEqual(got[0]["net_pct"], 100 * (1200 / 1100 - 1) - 0.1)
            con.close()

    def test_suspension_entry_and_exit(self):
        base = {1: bar(100, 100, 100), 2: bar(100, 101, 100), 3: bar(100, 102, 101),
                4: bar(101, 103, 102), 5: bar(102, 104, 103)}
        self.assertEqual(outcome({k: v for k, v in base.items() if k != 1}, [1, 2, 3], 0)[0], '未买入')
        p = {k: v for k, v in base.items() if k != 2}
        self.assertEqual(outcome(p, [1, 2, 3], 0)[:2], ('到期', 3))
        p = {k: v for k, v in base.items() if k != 3}
        self.assertEqual(outcome(p, [1, 2, 3, 4], 0)[:2], ('顺延', 4))
        # 第 3 日跌停顺延，第 4 日停牌，第 5 日才能退出。
        p = dict(base)
        p[3] = bar(100, 100, 90, oraw=100, craw=90, lraw=90, ref=100)
        p.pop(4)
        self.assertEqual(outcome(p, [1, 2, 3, 4, 5], 0)[:2], ('顺延', 5))

    def test_limit_down_rounding(self):
        # 参考价 10.05，跌停价 9.05；收最低 9.06 未到跌停。
        p = {1: bar(100, 100, 100), 2: bar(100, 100, 100),
             3: bar(90.6, 90.6, 90.6, oraw=906, craw=906, lraw=906, ref=1005)}
        self.assertEqual(outcome(p, [1, 2, 3], 0)[0], '到期')
        p[3] = bar(90.5, 90.5, 90.5, oraw=905, craw=905, lraw=905, ref=1005)
        self.assertEqual(outcome(p, [1, 2, 3], 0)[0], '待退出')

    def test_missing_reference_price(self):
        p = {1: bar(100, 100, 100, ref=0), 2: bar(100, 100, 100, ref=0), 3: bar(100, 100, 100, ref=0)}
        self.assertEqual(outcome(p, [1, 2, 3], 0)[0], '未买入')
        p[1] = (100, 100, 100, 100, 100, 100, None)
        self.assertEqual(outcome(p, [1, 2, 3], 0)[0], '未买入')
        # 卖出日缺少参考价，无法确认跌停，按无法退出顺延。
        p = {1: bar(100, 100, 100, ref=100), 2: bar(100, 100, 100, ref=100),
             3: bar(100, 100, 100, ref=0)}
        self.assertEqual(outcome(p, [1, 2, 3], 0)[0], '待退出')
        p[4] = bar(100, 100, 100, ref=100)
        self.assertEqual(outcome(p, [1, 2, 3, 4], 0)[:2], ('顺延', 4))

    def test_simulate_missing_signal_row_and_events_table(self):
        days = [20261218, 20261221, 20261222, 20261223]
        rows = [("sz000001", 20261221, 100, 100, 100, 100),
                ("sz000001", 20261222, 100, 100, 100, 100),
                ("sz000001", 20261223, 100, 100, 100, 100)]
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, {20261218: ["sz000001"]})
            con = make_db(days, rows)
            with self.assertRaisesRegex(ValueError, "缺少信号日收盘价"):
                list(simulate(con, root, 20261223))
            con.close()
            rows = [("sz000001", 20261218, 100, 100, 100, 100)] + rows
            con = make_db(days, rows, with_events=False)
            with self.assertRaisesRegex(ValueError, "adjust_events"):
                list(simulate(con, root, 20261223))
            con.close()

    def test_simulate_capital_reuse_and_pending(self):
        days = [20261218, 20261221, 20261222, 20261223, 20261224,
                20261225, 20261228, 20261229, 20261230, 20261231]
        rows = []
        for sym in ("sz000001", "sz000002", "sz000003", "sh600000"):
            for d in days:
                rows.append((sym, d, 100, 100, 100, 105 if d >= 20261223 else 100))
        with tempfile.TemporaryDirectory() as tmp:
            r = make_root(tmp, {20261218: ["sz000001"], 20261222: ["sz000002"],
                                20261223: ["sz000003"]})
            con = make_db(days, rows)
            got = {(x["signal"], x["symbol"]): x for x in simulate(con, r, 20261231)}
            self.assertEqual(got[(20261218, "sz000001")]["included"], 1)
            self.assertEqual(got[(20261218, "sz000001")]["status"], "到期")
            self.assertEqual(got[(20261222, "sz000002")]["included"], 0)
            self.assertEqual(got[(20261223, "sz000003")]["included"], 1)
            con.close()
        with tempfile.TemporaryDirectory() as tmp:
            # 截止在周二（第 2 日）时批次仍未到期。
            r = make_root(tmp, {20261218: ["sz000001"]})
            con = make_db(days[:3], rows)
            got = list(simulate(con, r, 20261222))
            self.assertEqual({(x["included"], x["status"], x["batch_net_pct"]) for x in got
                              if x["take_profit"] == 0}, {(1, "待退出", None)})
            con.close()

    def test_simulate_limit_down_deferral_blocks_next_batch(self):
        days = [20261218, 20261221, 20261222, 20261223, 20261224,
                20261225, 20261228, 20261229, 20261230, 20261231]
        rows = [("sz000001", 20261218, 100, 100, 100, 100),
                ("sz000001", 20261221, 100, 100, 100, 100),
                ("sz000001", 20261222, 100, 100, 100, 100),
                ("sz000001", 20261223, 100, 100, 90, 90),
                ("sz000001", 20261224, 92, 96, 91, 95)]
        for sym in ("sz000002", "sz000003", "sh600000"):
            for d in days:
                rows.append((sym, d, 100, 100, 100, 100))
        with tempfile.TemporaryDirectory() as tmp:
            r = make_root(tmp, {20261218: ["sz000001"], 20261223: ["sz000002"],
                                20261224: ["sz000003"]})
            con = make_db(days, rows)
            got = {(x["signal"], x["symbol"]): x for x in simulate(con, r, 20261231)}
            self.assertEqual((got[(20261218, "sz000001")]["status"],
                              got[(20261218, "sz000001")]["exit"]), ("顺延", 20261224))
            self.assertEqual(got[(20261223, "sz000002")]["included"], 0)
            self.assertEqual(got[(20261224, "sz000003")]["included"], 1)
            con.close()

    def test_cost_and_slippage(self):
        p = {1: bar(100, 100, 100), 2: bar(100, 105, 104), 3: bar(104, 110, 110)}
        _, _, base = outcome(p, [1, 2, 3], 0, cost=0.1)
        _, _, higher = outcome(p, [1, 2, 3], 0, cost=0.3)
        self.assertAlmostEqual(base - higher, 0.2)
        _, _, slipped = outcome(p, [1, 2, 3], 0, cost=0.1, slippage=0.01)
        self.assertAlmostEqual(slipped, 100 * (110 * 0.99 / 101 - 1) - 0.1)

    def test_slippage_does_not_raise_take_profit_trigger(self):
        p = {1: bar(100, 100, 100), 2: bar(105, 110, 109), 3: bar(109, 109, 108)}
        state, day, net = outcome(p, [1, 2, 3], 10, cost=0.1, slippage=0.01)
        self.assertEqual((state, day), ("止盈", 2))
        self.assertAlmostEqual(net, (110 * 0.99 / (100 * 1.01) - 1) * 100 - 0.1)

    def test_nonpositive_entry_is_rejected(self):
        for open_adj in (0, -1):
            with self.subTest(open_adj=open_adj):
                p = {1: bar(open_adj, 100, 100), 2: bar(100, 100, 100), 3: bar(100, 100, 100)}
                with self.assertRaisesRegex(ValueError, "非正入场价"):
                    outcome(p, [1, 2, 3], 0)

    def test_st_five_percent_limit_option(self):
        self.assertEqual(limit_price(1000, True, st=True), 1050)
        self.assertEqual(limit_price(1000, False, st=True), 950)
        p = {1: bar(1050, 1050, 1050, oraw=1050, craw=1050, lraw=1050, ref=1000),
             2: bar(1049, 1050, 1049, oraw=1049, craw=1049, lraw=1049, ref=1000),
             3: bar(1000, 1000, 950, oraw=1000, craw=950, lraw=950, ref=1000)}
        self.assertEqual(outcome(p, [1, 2, 3], 0, st=True)[0], "未买入")
        p[1] = bar(1049, 1050, 1049, oraw=1049, craw=1049, lraw=1049, ref=1000)
        self.assertEqual(outcome(p, [1, 2, 3], 0, st=True)[0], "待退出")
        self.assertEqual(outcome(p, [1, 2, 3], 0)[0], "到期")

    def test_buy_slippage_clamped_at_limit_up_after_applying_slippage(self):
        # Open at 1099 (1 cent below 1100 limit-up) with 1% slippage must clamp entry to 1100, not 1109.99.
        p = {1: bar(1099, 1100, 1099, oraw=1099, craw=1099, lraw=1099, ref=1000),
             2: bar(1100, 1100, 1100, oraw=1100, craw=1100, lraw=1100, ref=1099),
             3: bar(1100, 1100, 1100, oraw=1100, craw=1100, lraw=1100, ref=1100)}
        state, day, net = outcome(p, [1, 2, 3], 0, cost=0.0, slippage=0.01)
        self.assertEqual((state, day), ("到期", 3))
        # Entry clamped at 1100, exit at 1100 * 0.99 = 1089 -> net = (1089/1100 - 1)*100 = -1.0%
        self.assertAlmostEqual(net, -1.0, places=6)


if __name__ == '__main__':
    unittest.main()
