#!/usr/bin/env python3
"""Historical red carry-forward (5 Dec): a red row from before the last restart stays visible as historical red,
a pre-restart row that is proven is not carried, and the banner never goes green while historical red exists.
Run: HL_LIVE_ENV_FILE=/nonexistent python test_red_historical_carry.py"""
import os, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
tmp = Path(tempfile.mkdtemp(prefix="red_hist_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LEADER_NETWORK": "mainnet",
                   "HL_FOLLOWER_NETWORK": "testnet"})
import HL_Live_Copy_Service_Core as c
R = []
def check(n, ok, d=""):
    R.append(bool(ok)); print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))
A = "0x" + "c" * 40
c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"},
                                         "wallets": {A: {"enabled": True, "mode": "LIVE"}}})
W = c.AuditLogWriter()

def intent(iid, lifecycle):
    fill = c.LeaderFill(iid + "_fill", A, "ETH", "BUY", 100.0, 0.5, c.utc_now_ms(), "T")
    return c.Intent(iid, fill, "BUY", 0.5, 50.0, "ON", "fixed", "ENTRY_ALLOWED", lifecycle, "s", "", "LONG", 1.0, 1.0,
                    False, False, c.utc_now_ms(), "lifecycle=%s;" % lifecycle)

# before the restart: h1 is red with no proof, h3 is proven by a dust row
W.append_order_intent(intent("h1", "ENTRY"))
W.append_order_intent(intent("h3", "ADD"))
W.append_reconciliation("SEND_TERMINAL", "DUST_BELOW_MIN_NOTIONAL", leader_wallet=A, leader_fill_id="h3_fill", intent_id="h3",
                        coin="ETH", terminal_state="DUST_BELOW_MIN_NOTIONAL")
time.sleep(0.01)
c.atomic_write_json(c.SERVICE_STATE_FILE, {"started_at_ms": c.utc_now_ms()})
time.sleep(0.01)
W.append_order_intent(intent("h2", "ENTRY"))                                 # after the restart, no proof: current red

hc = c.build_live_integrity_status()["hard_copy_invariant"]
hist = {r.get("intent_id") for r in (hc.get("historical_unresolved_active_red_rows") or [])}
cur = {r.get("intent_id") for r in (hc.get("active_red_rows_all") or [])}
check("R11_PRE_RESTART_RED_CARRIED_FORWARD", "h1" in hist and int(hc.get("historical_unresolved_active_red_count") or 0) >= 1,
      (sorted(hist), hc.get("historical_unresolved_active_red_count")))
check("R12_PRE_RESTART_PROVEN_NOT_CARRIED", "h3" not in hist, sorted(hist))
check("R13_POST_RESTART_RED_IS_CURRENT", "h2" in cur and "h1" not in cur, sorted(cur))

# the banner must not go green while historical red exists
import HL_Copy_App_SSOT as ui
now = c.utc_now_ms()
state = {"created_at_ms": now, "last_state_write_ms": now, "networks": {"leader": "mainnet", "follower": "testnet"},
         "master_real_orders_enabled": True, "entry_sends_blocked_reason": "", "sender_key_invalid": ""}
integ = {"status": "GREEN", "available": True, "reasons": [], "counts": {},
         "hard_copy_invariant": {"counts": {"ACTIVE_RED": 0}, "active_red_rows": [],
                                 "historical_unresolved_active_red_count": 1}}
b = ui._build_health_summary(state, integ, now)
check("R14_BANNER_NOT_GREEN_WITH_HISTORICAL_RED", b["level"] != "green" and "historical" in b["text"].lower(), b)

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
if __name__ == "__main__":
    sys.exit(1 if False in R else 0)
