import sqlite3
import unittest

import numpy as np
import pandas as pd

from backtest_v21 import market_calendar, profit_history
from backtest_v22_portfolio import BUY_FEE, SELL_FEE, simulate


class PointInTimeTests(unittest.TestCase):
    def test_exchange_holiday_does_not_interrupt_next_session(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE trading_calendar(date INTEGER, is_trading INTEGER)")
            db.executemany("INSERT INTO trading_calendar VALUES(?,?)",
                           [(20181228, 1), (20181231, 1), (20190101, 0), (20190102, 1)])
            self.assertEqual(market_calendar(db, 20190102).tolist(), [20181228, 20190102])

    def test_profit_growth_uses_disclosed_periods_and_keeps_negative_values(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE financials(symbol,avail_date,report_date,f184,f096)")
            db.executemany("INSERT INTO financials VALUES(?,?,?,?,?)", [
                ("stock", 20230430, 20230331, 20, 100),
                ("stock", 20240429, 20240331, 0, 80),
                ("stock", 20240701, 20230630, -90, 55),
                ("stock", 20250430, 20250331, -21, 60),
            ])
            dates = np.array([20230429, 20240428, 20240429, 20240701, 20250430])
            growth, derived = profit_history(db, "stock", dates, 20250430)
            np.testing.assert_allclose(growth, [np.nan, 20, 0, 0, -21])
            np.testing.assert_allclose(derived, [np.nan, np.nan, -20, -20, -25])


class PortfolioTests(unittest.TestCase):
    def test_slot_reuse_and_fees_at_next_open(self):
        class Prices:
            def at(self, symbol, date, *, opening, exact=False):
                return {2: 100, 3: 120, 4: 130}[date]

        orders = pd.DataFrame([
            {"symbol": "a", "signal_date": 1, "entry_date": 2, "sell_any_exit": 3, "bias_value": -20},
            {"symbol": "b", "signal_date": 1, "entry_date": 2, "sell_any_exit": 3, "bias_value": -30},
            {"symbol": "c", "signal_date": 2, "entry_date": 3, "sell_any_exit": 4, "bias_value": -10},
        ])
        nav, trades = simulate(Prices(), np.array([1, 2, 3, 4]), orders, 1, "deepest")
        self.assertEqual(trades["symbol"].tolist(), ["b", "c"])
        self.assertEqual(nav["positions"].tolist(), [0, 1, 1, 0])
        self.assertTrue((nav["cash"] >= 0).all())
        self.assertAlmostEqual(trades["return"].iloc[0], 1.2 * (1 - SELL_FEE) / (1 + BUY_FEE) - 1)


if __name__ == "__main__":
    unittest.main()
