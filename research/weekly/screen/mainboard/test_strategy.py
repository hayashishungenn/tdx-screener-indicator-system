import tempfile
import unittest
from pathlib import Path

import strategy
from simulate import outcome


class StrategyTest(unittest.TestCase):
    def test_cutoff(self):
        self.assertEqual(strategy.cutoff_date(20240229), '20220228')

    def test_two_limits(self):
        rows = [dict(date=i, cr=p, hr=p) for i,p in enumerate([1000,1100,1210])]
        self.assertTrue(strategy.limit_runs(rows))
        rows[-1]['hr'] += 1
        self.assertFalse(strategy.limit_runs(rows))

    def test_branches(self):
        chan = dict(trend='盘整', active_pos='中枢上方')
        d = dict(chan=chan, wave=dict(status='impulse_abc', main=dict(up=True,end_date=20240102)))
        self.assertTrue(strategy.is_A(d,d,'20240102'))
        self.assertFalse(strategy.is_A(d,d,'20240103'))
        self.assertTrue(strategy.is_B(d,d,dict(ok=True)))
        chan['active_pos'] = '中枢下方'
        self.assertFalse(strategy.is_B(d,d,dict(ok=True)))

    def test_margin_dates(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root)/'snap.csv'
            p.write_text('date,symbol\n20250103,sh600000\n20250102,sz000001\n',encoding='utf-8')
            with self.assertRaises(ValueError):
                strategy.margin_set(p,20250103)

    def test_exit(self):
        p = {1:(100,120,108,100,108,99,100),2:(112,115,111,112,111,110,108),
             3:(108,108,100,108,100,100,111),4:(102,104,101,102,101,99,100)}
        self.assertEqual(outcome(p,[1],10)[0], '待退出')
        self.assertAlmostEqual(outcome(p,[1,2],10)[2],11.9)
        self.assertEqual(outcome(p,[1,2,3],0)[0],'待退出')
        self.assertEqual(outcome(p,[1,2,3,4],0)[:2],('顺延',4))
        self.assertEqual(outcome({},[1],0)[0],'未买入')
        self.assertEqual(outcome({},[],0)[0],'待开盘')
