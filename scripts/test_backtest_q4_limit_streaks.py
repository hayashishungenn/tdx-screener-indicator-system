import unittest

import numpy as np

from backtest_q4_limit_streaks import streak_return


class QuarterStreakTests(unittest.TestCase):
    def test_quarter_first_zero_does_not_wrap_to_last_bar(self):
        adjusted = np.array([[10, 11, 12, 13], [20, 21, 22, 23]], dtype=float)
        self.assertTrue(np.isnan(streak_return(adjusted, last=1, quarter_first=0)))
        self.assertAlmostEqual(streak_return(adjusted, last=1, quarter_first=1),
                               23 / 13 - 1)


if __name__ == "__main__":
    unittest.main()
