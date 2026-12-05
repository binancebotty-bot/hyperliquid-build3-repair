#!/usr/bin/env python3
"""Red classifier proof (5 Dec, coordinator ruling): a no-send ENTRY or ADD row is red only when it has no terminal proof.
(1) DUST_BELOW_MIN_NOTIONAL, INVALID_WIRE_SIZE and RISK_OR_BUDGET_BLOCK rows are proof for ENTRY/ADD.
(2) MISSED_ENTRY_ALREADY_RESTING is proof only when the resting order it cites filled and matched a live fill.
(3) LEADER_FILL_MERGED_INTO_ORDER is proof only when the carrying order has an ORDER_FILLED send and a live fill.
Closes stay strict. Drives the engine's real build_live_integrity_status() on the real audit writers.
Run: HL_LIVE_ENV_FILE=/nonexistent python test_red_classifier_proof.py"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
tmp = Path(tempfile.mkdtemp(prefix="red_proof_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LEADER_NETWORK": "mainnet",
                   "HL_FOLLOWER_NETWORK": "testnet"})
import HL_Live_Copy_Service_Core as c
R = []
def check(n, ok, d=""):
    R.append(bool(ok)); print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))
A = "0x" + "b" * 40
c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"},
                                         "wallets": {A: {"enabled": True, "mode": "LIVE"}}})
W = c.AuditLogWriter()
PX = 100.0

def intent(iid, coin, lifecycle, side="BUY", size=0.5):
    fill = c.LeaderFill(iid + "_fill", A, coin, side, PX, size, c.utc_now_ms(), "T")
    reduce = lifecycle in {"EXIT", "REDUCE", "CLOSE"}
    return c.Intent(iid, fill, side, size, size * PX, "ON", "fixed", "ENTRY_ALLOWED", lifecycle, "s", "", "LONG", 1.0, 1.0,
                    reduce, reduce, c.utc_now_ms(), "lifecycle=%s;" % lifecycle)

def recon(iid, event, status, terminal="", reject="", notes="", coin="BTC"):
    W.append_reconciliation(event, status, leader_wallet=A, leader_fill_id=iid + "_fill", intent_id=iid, coin=coin,
                            terminal_state=terminal, reject_category=reject, notes=notes)

def send(iid, status, oid="", coin="BTC"):
    W.append_send_attempt({"created_at": c.utc_now_iso(), "created_at_ms": c.utc_now_ms(), "attempt_id": iid + "_att",
                           "intent_id": iid, "leader_fill_id": iid + "_fill", "leader_wallet": A, "coin": coin, "side": "BUY",
                           "copy_size": 0.5, "status": status, "exchange_order_id": oid})

def live_fill(iid, oid, coin="BTC", size=0.5):
    W.append_live_fill({"created_at": c.utc_now_iso(), "created_at_ms": c.utc_now_ms(), "copy_fill_id": iid + "_cf",
                        "intent_id": iid, "leader_fill_id": iid + "_fill", "leader_wallet": A, "coin": coin, "side": "BUY",
                        "fill_price": PX, "fill_size": size, "exchange_order_id": oid, "source": "T"})

# scenarios: each row is its own intent, so the classifier reads them independently
W.append_order_intent(intent("s1", "BTC", "ENTRY")); recon("s1", "SEND_TERMINAL", "DUST_BELOW_MIN_NOTIONAL", "DUST_BELOW_MIN_NOTIONAL")
W.append_order_intent(intent("s2", "BTC", "ADD")); recon("s2", "SEND_TERMINAL", "INVALID_WIRE_SIZE", "INVALID_WIRE_SIZE")
W.append_order_intent(intent("s3", "BTC", "ADD")); recon("s3", "SEND_TERMINAL", "ENTRY_BLOCKED_RISK", "ENTRY_BLOCKED_RISK", reject="RISK_OR_BUDGET_BLOCK")
W.append_order_intent(intent("s4", "BTC", "ADD"))                                    # no proof at all: stays red
W.append_order_intent(intent("s5", "BTC", "ADD")); recon("s5", "SEND_TERMINAL", "MISSED_ENTRY_ALREADY_RESTING",
                      "MISSED_ENTRY_ALREADY_RESTING", notes="a buy entry limit is already resting (order 9001, 0.5 @ 100)")
live_fill("s5", "9001")                                                              # the resting order filled and matched
W.append_order_intent(intent("s6", "BTC", "ADD")); recon("s6", "SEND_TERMINAL", "MISSED_ENTRY_ALREADY_RESTING",
                      "MISSED_ENTRY_ALREADY_RESTING", notes="a buy entry limit is already resting (order 9002, 0.5 @ 100)")
W.append_order_intent(intent("s7", "BTC", "EXIT", side="SELL")); recon("s7", "SEND_TERMINAL", "DUST_BELOW_MIN_NOTIONAL", "DUST_BELOW_MIN_NOTIONAL")
W.append_order_intent(intent("s8", "BTC", "ENTRY")); recon("s8", "FILL_MERGED", "LEADER_FILL_MERGED_INTO_ORDER", notes="merged")
W.append_order_intent(intent("s9", "BTC", "ENTRY")); recon("s9", "FILL_MERGED", "LEADER_FILL_MERGED_INTO_ORDER", notes="merged")
send("s9", "ORDER_FILLED", oid="9003"); live_fill("s9", "9003")                       # the carrying order filled and matched
W.append_order_intent(intent("s11", "BTC", "ENTRY")); recon("s11", "FILL_MERGED", "LEADER_FILL_MERGED_INTO_ORDER", notes="merged")
send("s11", "ORDER_FILLED", oid="9004")                                              # filled, but no live fill: stays red

# (2b) a resting order is proof only when its fills sum to its size: 10 resting, 3 filled stays red; 6+4 is proof
W.append_order_intent(intent("s12", "BTC", "ADD")); recon("s12", "SEND_TERMINAL", "MISSED_ENTRY_ALREADY_RESTING",
                      "MISSED_ENTRY_ALREADY_RESTING", notes="a buy entry limit is already resting (order 9005, 10 @ 100)")
live_fill("s12", "9005", size=3.0)
W.append_order_intent(intent("s13", "BTC", "ADD")); recon("s13", "SEND_TERMINAL", "MISSED_ENTRY_ALREADY_RESTING",
                      "MISSED_ENTRY_ALREADY_RESTING", notes="a buy entry limit is already resting (order 9006, 10 @ 100)")
live_fill("s13a", "9006", size=6.0); live_fill("s13b", "9006", size=4.0)

st = c.build_live_integrity_status()
RED = {r.get("intent_id"): r.get("classification") for r in st["hard_copy_invariant"].get("active_red_rows_all", [])}
def got(i): return RED.get(i, "NOT_RED")

check("R1_ENTRY_DUST_IS_PROOF", got("s1") != "ACTIVE_RED", got("s1"))
check("R2_ADD_INVALID_SIZE_IS_PROOF", got("s2") != "ACTIVE_RED", got("s2"))
check("R3_ADD_RISK_BLOCK_IS_PROOF", got("s3") != "ACTIVE_RED", got("s3"))
check("R4_ADD_WITH_NO_PROOF_STAYS_RED", got("s4") == "ACTIVE_RED", got("s4"))
check("R5_RESTING_FILLED_AND_MATCHED_IS_PROOF", got("s5") != "ACTIVE_RED", got("s5"))
check("R6_RESTING_STILL_OPEN_STAYS_RED", got("s6") == "ACTIVE_RED", got("s6"))
check("R7_MERGED_NO_SEND_STAYS_RED", got("s8") == "ACTIVE_RED", got("s8"))
check("R8_MERGED_FILLED_AND_MATCHED_IS_PROOF", "s9" not in RED, got("s9"))
check("R9_MERGED_FILL_WITHOUT_LIVE_FILL_STAYS_RED", got("s11") == "ACTIVE_RED", got("s11"))
check("R10_CLOSE_DUST_NEVER_CLEARED", got("s7") == "ACTIVE_RED", got("s7"))
check("R11_PARTIAL_RESTING_FILL_STAYS_RED", got("s12") == "ACTIVE_RED", got("s12"))
check("R12_RESTING_FILLS_SUM_TO_SIZE_IS_PROOF", "s13" not in RED, got("s13"))

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
if __name__ == "__main__":
    sys.exit(1 if False in R else 0)
