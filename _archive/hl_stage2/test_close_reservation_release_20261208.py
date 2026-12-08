"""A close reservation must never block a real close forever: unknown results age out, a flat sleeve drops them."""
import tempfile
import unittest
from pathlib import Path

import HL_Live_Copy_Service_Core as core

S = "sleeve:0xaaa:BTC"


class ReservationRelease(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.led = core.ManualLedger(Path(self.tmp.name) / "ledger.json")

    def test_unknown_result_reservation_ages_out(self):
        self.assertEqual(self.led.reserve_close(S, "i1", 5.0, 5.0), 5.0)  # sent, result unknown: never settled
        self.assertEqual(self.led.reserve_close(S, "i2", 5.0, 5.0), 0.0)  # still held: no double sell
        self.led._close_reserved()["i1"]["ts_ms"] -= 10 * 60 * 1000
        self.assertEqual(self.led.reserve_close(S, "i3", 5.0, 5.0), 5.0, "an old unknown reservation must not block a real close")

    def test_flat_sleeve_drops_its_reservations(self):
        self.assertEqual(self.led.reserve_close(S, "i1", 5.0, 5.0), 5.0)
        self.assertEqual(self.led.reserve_close(S, "i2", 5.0, 0.0), 0.0)  # sleeve flat (the close was never booked)
        self.assertEqual(self.led.reserve_close(S, "i3", 5.0, 5.0), 5.0, "a new sleeve must not inherit a dead reservation")


if __name__ == "__main__":
    unittest.main()
