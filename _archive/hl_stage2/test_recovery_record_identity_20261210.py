"""R1 (coordinator item, 10 Dec): the supplemental recovery placement must write a send-attempt record that carries the
REAL order's identity: its own cloid, the reservation id it closes, and the attempt id the normal send path uses
(stable_hash(["attempt", intent_id, cloid])). The old record reused the IOC intent id with an attempt id built from
the oid, so the IOC's row and the recovery's row looked like one attempt to durable replay.
Run: python -I -u test_recovery_record_identity_20261210.py   (from _archive/hl_stage2)"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="recovery_record_"))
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

W = "0x" + "c" * 40
IOC_ID = "ioc-intent-1"
RES_ID = "ioc-intent-1:remainder"          # the reservation the recovery close sits under
RECOVERY_CLOID = c.generate_cloid(f"{RES_ID}:exit-recovery:0.4:100.0:Gtc")


def intent(intent_id=IOC_ID):
    fill = SimpleNamespace(leader_fill_id="lf-1", leader_wallet=W, coin="BTC", price=100.0)
    return SimpleNamespace(intent_id=intent_id, fill=fill, copy_side="SELL", sleeve_id="sl-1", position_id="p-1",
                           wallet_position_before=-1.0, coin_net_before=-1.0)


def record(rows, rec_intent_id, cloid):
    stub = SimpleNamespace(audit=SimpleNamespace(append_send_attempt=rows.append))
    c.SenderGateway._record_placed_order(stub, intent(IOC_ID), "9001", 0.4, 100.0, False, "REAL_GTC_RECOVERY_CLOSE",
                                         "EXIT_RECOVERY_ACTIVE", "STANDING_LIMIT_CLOSE", "recovery",
                                         intent_id=rec_intent_id, cloid=cloid)


class RecoveryRecordCarriesOwnIdentity(unittest.TestCase):
    def test_record_names_the_recovery_order_not_the_ioc(self):
        """Red on the old code: no intent_id/cloid parameters, and the row reuses the IOC intent id."""
        rows = []
        record(rows, RES_ID, RECOVERY_CLOID)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["intent_id"], RES_ID, "recovery row carries the IOC intent id")
        self.assertEqual(row["cloid"], RECOVERY_CLOID, "recovery row lacks the real order's cloid")
        self.assertEqual(row["attempt_id"], c.stable_hash(["attempt", RES_ID, RECOVERY_CLOID]),
                         "attempt id is not the one the normal send path derives for this physical order")

    def test_recovery_attempt_is_distinct_from_the_ioc_attempt(self):
        rows = []
        record(rows, RES_ID, RECOVERY_CLOID)
        ioc_attempt = c.stable_hash(["attempt", IOC_ID, c.generate_cloid(IOC_ID)])
        self.assertNotEqual(rows[0]["attempt_id"], ioc_attempt)

    def test_replaying_the_same_placement_names_the_same_attempt(self):
        """Durable replay keys on attempt_id: recording the same physical order twice must resolve to one identity."""
        rows = []
        record(rows, RES_ID, RECOVERY_CLOID)
        record(rows, RES_ID, RECOVERY_CLOID)
        self.assertEqual(len({r["attempt_id"] for r in rows}), 1)


if __name__ == "__main__":
    unittest.main()
