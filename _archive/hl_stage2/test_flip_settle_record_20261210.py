"""F1 (Boss ruling, 10 Dec): a missing reservation is NOT positive settlement proof. A flip open may be released only
when the ledger holds a durable settlement record for that specific closing intent AND the sleeve has left the
pre-flip side. Red-first: test_missing_reservation_is_not_settlement fails on the old rule.
Run: python -I -u test_flip_settle_record_20261210.py   (from _archive/hl_stage2)"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="flip_settle_record_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LIVE_CONFIG_FILE": str(TMP / "live_config.json"),
    "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0",
    "HL_LIVE_HL_PRIVATE_KEY": "test-stub-key",
})
sys.path.insert(0, str(HERE))
import sys as _iso_sys, os as _iso_os
_iso_sys.path.insert(0, _iso_os.path.dirname(_iso_os.path.abspath(__file__)))
import _test_isolation  # noqa: F401  (test data and network isolation)
import HL_Live_Copy_Service_Core as c  # noqa: E402

W = "0x" + "b" * 40
COIN = "BTC"


def flip_intent(close_id="close-x", pre=-1):
    notes = "lifecycle=ENTRY;pre_flip_sign=%d;flip_close=%s" % (pre, close_id)
    return SimpleNamespace(notes=notes, fill=SimpleNamespace(leader_wallet=W, coin=COIN))


def settled_check(led, intent, sleeve_now):
    led.wallet_coin_position = lambda _w, _c: sleeve_now  # the sleeve has crossed to 0 (pre-flip side gone)
    stub = SimpleNamespace(ledger=led)
    return c.LiveCopyCore._flip_close_settled(stub, intent)


class FlipSettlementNeedsRecord(unittest.TestCase):
    def test_missing_reservation_is_not_settlement(self):
        """Red on the old rule: no reservation and no record, sleeve crossed -> old code returned True."""
        led = c.ManualLedger(path=TMP / "no_record.json")
        self.assertFalse(settled_check(led, flip_intent("close-never-reserved"), 0.0),
                         "a missing reservation was accepted as settlement")

    def test_booked_close_is_settled(self):
        led = c.ManualLedger(path=TMP / "booked.json")
        self.assertEqual(led.reserve_close("sleeve-b", "close-b", 1.0, 1.0), 1.0)
        led.settle_close("close-b", booked=1.0)
        self.assertTrue(settled_check(led, flip_intent("close-b"), 0.0))

    def test_reserved_close_is_not_settled(self):
        led = c.ManualLedger(path=TMP / "reserved.json")
        led.reserve_close("sleeve-r", "close-r", 1.0, 1.0)
        self.assertFalse(settled_check(led, flip_intent("close-r"), 0.0))

    def test_record_for_other_close_does_not_settle_this_flip(self):
        led = c.ManualLedger(path=TMP / "other.json")
        led.reserve_close("sleeve-o", "close-other", 1.0, 1.0)
        led.settle_close("close-other", booked=1.0)
        self.assertFalse(settled_check(led, flip_intent("close-this"), 0.0))

    def test_settlement_record_survives_restart(self):
        path = TMP / "restart.json"
        led = c.ManualLedger(path=path)
        led.reserve_close("sleeve-s", "close-s", 1.0, 1.0)
        led.settle_close("close-s", booked=1.0)
        led2 = c.ManualLedger(path=path)  # a restart reads the durable record back
        self.assertTrue(settled_check(led2, flip_intent("close-s"), 0.0))

    def test_sleeve_not_crossed_is_not_settled(self):
        led = c.ManualLedger(path=TMP / "uncrossed.json")
        led.reserve_close("sleeve-u", "close-u", 1.0, 1.0)
        led.settle_close("close-u", booked=1.0)
        self.assertFalse(settled_check(led, flip_intent("close-u"), -1.0))


if __name__ == "__main__":
    unittest.main()
