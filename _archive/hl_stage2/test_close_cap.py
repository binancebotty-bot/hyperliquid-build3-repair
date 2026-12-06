"""Red-first test for the 18:47 LIT overshoot.

A close may never be larger than the leader's own sleeve, and never larger than the exchange's
confirmed net on that coin and side. The 18:47 BUY 20 was sized from a sleeve of -20 while the
exchange held -15, so the extra 5 opened a long that nobody intended.
"""
import unittest

from close_cap import capped_close_size


class CapClose(unittest.TestCase):
    def test_sleeve_larger_than_exchange_is_capped_at_exchange(self):
        # sleeve says short 20, exchange coin net says short 15: only 15 may be closed
        self.assertEqual(capped_close_size(sleeve_signed=-20.0, exchange_net=-15.0, fill_size=20.0, close_side="BUY"), 15.0)

    def test_sleeve_smaller_than_exchange_is_capped_at_sleeve(self):
        # another leader holds the rest of the coin; this sleeve may only close its own 5
        self.assertEqual(capped_close_size(sleeve_signed=-5.0, exchange_net=-15.0, fill_size=20.0, close_side="BUY"), 5.0)

    def test_fill_size_caps_too(self):
        self.assertEqual(capped_close_size(sleeve_signed=-20.0, exchange_net=-20.0, fill_size=8.0, close_side="BUY"), 8.0)

    def test_no_close_when_exchange_is_on_the_same_side(self):
        # exchange is long but the sleeve is short: a BUY would open, so the close size is zero
        self.assertEqual(capped_close_size(sleeve_signed=-20.0, exchange_net=5.0, fill_size=20.0, close_side="BUY"), 0.0)


if __name__ == "__main__":
    unittest.main()
