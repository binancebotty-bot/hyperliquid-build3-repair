"""SET-001: unresolved live closes stay reserved; an unsubmitted flat-sleeve plan is removable."""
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

    def test_set001_unknown_result_reservation_never_ages_out(self):
        self.assertEqual(self.led.reserve_close(S, "i1", 5.0, 5.0), 5.0)
        self.led.settle_close("i1", hold=True)
        self.assertEqual(self.led.reserve_close(S, "i2", 5.0, 5.0), 0.0)
        self.led._close_reserved()["i1"]["ts_ms"] -= 10 * 60 * 1000
        self.assertEqual(self.led.reserve_close(S, "i3", 5.0, 5.0), 0.0, "a possibly live close cannot age out")
        self.assertEqual(self.led.reserve_close("other-sleeve", "other", 5.0, 5.0), 5.0)

    def test_set001_flat_sleeve_drops_unheld_reservations(self):
        self.assertEqual(self.led.reserve_close(S, "i1", 5.0, 5.0), 5.0)
        self.assertEqual(self.led.reserve_close(S, "i2", 5.0, 0.0), 0.0)
        reloaded = core.ManualLedger(Path(self.tmp.name) / "ledger.json")
        self.assertEqual(reloaded._close_reserved(), {})
        self.assertEqual(self.led.reserve_close(S, "i3", 5.0, 5.0), 5.0, "a new sleeve must not inherit a dead reservation")


if __name__ == "__main__":
    unittest.main()
