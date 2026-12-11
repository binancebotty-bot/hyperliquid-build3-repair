"""Red tests for the flip/replay owner batch (R2: plural standing-close cancel keeps proven unbooked fills)."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="flip_replay_owner_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_CONFIG_FILE": str(TMP / "live-config.json"),
                   "HL_LIVE_ENV_FILE": str(TMP / "missing.env"), "HL_LEADER_NETWORK": "testnet"})
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as c  # noqa: E402

RESULTS: list = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok)))
    print(f"RESULT::{name}_{'PASS' if ok else 'FAIL'} | {detail}")


class RecordingLedger:
    def __init__(self) -> None:
        self.settles: list = []

    def settle_close(self, intent_id, booked=0.0, final_size=None, hold=False):
        self.settles.append((intent_id, final_size))


def test_r2_plural_cancel_keeps_proven_unbooked_fills() -> None:
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter())
    c.STANDING_CLOSES_FILE = TMP / "r2" / "standing.json"
    gw._standing_closes = {"wallet|BTC": {"oid": "777", "size": 1.0, "side": "SELL", "coin": "BTC", "wallet": "0xw",
                                          "intent_id": "standing-1", "reservation_id": "standing-1:remainder",
                                          "netted_size": 0.0}}
    gw.audit = SimpleNamespace(append_reconciliation=lambda *a, **k: None)
    gw._resting_lock = threading.Lock()
    gw.ledger = RecordingLedger()
    gw._cancel_order = lambda exchange, sdk_coin, o: {"response": {"data": {"statuses": ["success"]}}}
    gw._exchange_client_for_coin = lambda coin: (object(), "BTC")
    gw._standing_filled_size_strict = lambda oid, size: 0.4  # 0.4 filled before the cancel, not yet booked
    row = {**dict(gw._standing_closes["wallet|BTC"]), "sleeve_id": "wallet|BTC"}
    gw._withdraw_standing_closes([row], None)
    settle = [s for s in gw.ledger.settles if s[0] == "standing-1:remainder"]
    check("R2_PLURAL_CANCEL_KEEPS_PROVEN_FILLS", settle and abs(settle[0][1] - 0.4) < 1e-9, str(gw.ledger.settles))


def test_f2_failed_flip_release_clears_merged_ids_from_idem_set() -> None:
    core = c.LiveCopyCore.__new__(c.LiveCopyCore)
    core.dedupe = SimpleNamespace(release_leader=lambda fid: None)
    core._idem_lock = threading.Lock()
    core._idem_accepted = {"parent-1", "merged-2", "merged-3", "other"}
    fill = SimpleNamespace(leader_fill_id="parent-1", leader_wallet="0xw", coin="BTC", side="B", timestamp_ms=1,
                           size=1.0, price=1.0)
    core._release_failed_flip_hold("parent-1", ["merged-2", "merged-3"], fill)
    leftover = sorted(core._idem_accepted)
    check("F2_MERGED_IDS_RELEASED_WITH_DURABLE_IDS", leftover == ["other"], str(leftover))


if __name__ == "__main__":
    test_r2_plural_cancel_keeps_proven_unbooked_fills()
    test_f2_failed_flip_release_clears_merged_ids_from_idem_set()
    failed = [n for n, ok in RESULTS if not ok]
    print(f"TOTAL={len(RESULTS)} FAILED={len(failed)}")
    sys.exit(1 if failed else 0)
