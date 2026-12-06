#!/usr/bin/env python3
"""Held closes are valid proof (6 Dec): a close held in the pending-close balance (PENDING_CLOSE_DEFERRED) is the engine's
designed terminal state, so it is not red. The catch-all must not add a second BLOCKED_SEND_UNCLASSIFIED row for it.
A close with no hold row stays red (closes stay strict).
Run: HL_LIVE_ENV_FILE=/nonexistent python test_pending_close_proof.py"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
tmp = Path(tempfile.mkdtemp(prefix="pending_proof_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LEADER_NETWORK": "mainnet",
                   "HL_FOLLOWER_NETWORK": "testnet"})
import HL_Live_Copy_Service_Core as c
R = []
def check(n, ok, d=""):
    R.append(bool(ok)); print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))
A = "0x" + "d" * 40
B = "0x" + "e" * 40
c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"},
                                         "wallets": {A: {"enabled": True, "mode": "LIVE"}, B: {"enabled": True, "mode": "LIVE"}}})
W = c.AuditLogWriter()
PL = c.PendingCloseLedger()
PX = 46000.0

def intent(iid, side="SELL", size=0.00002, wallet=None):
    fill = c.LeaderFill(iid + "_fill", wallet or A, "BTC", side, PX, size, c.utc_now_ms(), "T")
    return c.Intent(iid, fill, side, size, size * PX, "ON", "fixed", "EXIT_ALLOWED", "EXIT", "s", "", "LONG", 1.0, 1.0,
                    True, True, c.utc_now_ms(), "lifecycle=EXIT;")

def recon(iid, event, status, terminal="", wallet=None):
    W.append_reconciliation(event, status, leader_wallet=wallet or A, leader_fill_id=iid + "_fill", intent_id=iid, coin="BTC",
                            terminal_state=terminal, notes="held")

PL.add(A, "BTC", "SELL", 0.00015, c.utc_now_ms())
# P1: a held close with its hold row is proof
W.append_order_intent(intent("p1")); recon("p1", "PENDING_CLOSE_DEFERRED", "HELD_UNTIL_SENT", "PENDING_CLOSE_DEFERRED")
# P2: the real pattern: hold row plus the catch-all row the send path wrote (must no longer be written, but must stay proven)
W.append_order_intent(intent("p2")); recon("p2", "PENDING_CLOSE_DEFERRED", "HELD_UNTIL_SENT", "PENDING_CLOSE_DEFERRED")
recon("p2", "SEND_TERMINAL", "BLOCKED_SEND_UNCLASSIFIED", "BLOCKED_SEND_UNCLASSIFIED")
# P3: a close with no hold row stays red (closes stay strict)
W.append_order_intent(intent("p3"))
# P5: the hold row exists but the live pending balance was cleared: the close is not held any more, so it stays red
W.append_order_intent(intent("p5", wallet=B)); recon("p5", "PENDING_CLOSE_DEFERRED", "HELD_UNTIL_SENT", "PENDING_CLOSE_DEFERRED", wallet=B)
PL.add(B, "BTC", "SELL", 0.0001, c.utc_now_ms()); PL.clear(B, "BTC")
# P4: the catch-all must not treat a held close as unclassified
check("P4_CATCHALL_SKIPS_PENDING_CLOSE_DEFERRED", c.send_block_needs_unclassified_terminal("PENDING_CLOSE_DEFERRED") is False)

RED = {r.get("intent_id"): r.get("classification") for r in
       c.build_live_integrity_status()["hard_copy_invariant"].get("active_red_rows_all", [])}
check("P1_HELD_CLOSE_IS_PROOF", RED.get("p1") != "ACTIVE_RED", RED.get("p1"))
check("P2_HELD_CLOSE_WITH_CATCHALL_ROW_IS_PROOF", RED.get("p2") != "ACTIVE_RED", RED.get("p2"))
check("P5_HOLD_CLEARED_BALANCE_STAYS_RED", RED.get("p5") == "ACTIVE_RED", RED.get("p5"))
check("P3_CLOSE_WITHOUT_HOLD_STAYS_RED", RED.get("p3") == "ACTIVE_RED", RED.get("p3"))

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
if __name__ == "__main__":
    sys.exit(1 if False in R else 0)
