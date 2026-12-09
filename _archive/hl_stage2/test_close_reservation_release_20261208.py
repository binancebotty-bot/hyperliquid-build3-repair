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

    def tearDown(self):
        self.tmp.cleanup()

    def test_set004_unknown_result_reservation_does_not_age_out(self):
        self.assertEqual(self.led.reserve_close(S, "i1", 5.0, 5.0), 5.0)
        self.assertEqual(self.led.reserve_close(S, "i2", 5.0, 5.0), 0.0)
        self.led._close_reserved()["i1"]["ts_ms"] -= 10 * 60 * 1000
        self.assertEqual(self.led.reserve_close(S, "i3", 5.0, 5.0), 0.0, "an unresolved order may still fill")

    def test_set004_flat_sleeve_keeps_unproven_reservations_across_restart(self):
        self.assertEqual(self.led.reserve_close(S, "i1", 5.0, 5.0), 5.0)
        self.assertEqual(self.led.reserve_close(S, "i2", 5.0, 0.0), 0.0)
        reloaded = core.ManualLedger(Path(self.tmp.name) / "ledger.json")
        self.assertIn("i1", reloaded._close_reserved())
        self.assertEqual(reloaded.reserve_close(S, "i3", 5.0, 5.0), 0.0, "a possibly live order still owns the close")


if __name__ == "__main__":
    unittest.main()
