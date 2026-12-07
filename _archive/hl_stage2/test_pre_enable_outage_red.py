"""Red: a fill from during an outage, after the wallet was enabled and before the engine restarted, must not be
treated as pre-enable history. Boss ruling: pre-enable silence keys on the wallet's enable time only, never on engine start.
Run: python test_pre_enable_outage_red.py  (exit 0 = pass)
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as core  # noqa: E402

WALLET = "0x" + "d" * 40
DAY = 86400000


class PreEnableOutage(unittest.TestCase):
    def test_outage_fill_after_enable_is_not_pre_enable(self):
        now = core.utc_now_ms()
        store = core.DedupeStore({}, state_dir=Path(tempfile.mkdtemp()))
        store.live_start_ms = now                      # engine restarted now
        store.set_enable_times({WALLET: now - 3 * DAY})  # wallet enabled three days ago
        outage_fill_ts = now - 2 * DAY                 # during an outage: after enable, before restart
        self.assertFalse(store.pre_enable(WALLET, outage_fill_ts))

    def test_fill_before_enable_is_still_pre_enable(self):
        now = core.utc_now_ms()
        store = core.DedupeStore({}, state_dir=Path(tempfile.mkdtemp()))
        store.live_start_ms = now
        store.set_enable_times({WALLET: now - 3 * DAY})
        self.assertTrue(store.pre_enable(WALLET, now - 4 * DAY))


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestLoader().loadTestsFromTestCase(PreEnableOutage))
    sys.exit(0 if result.wasSuccessful() else 1)
