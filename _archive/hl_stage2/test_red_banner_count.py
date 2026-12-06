#!/usr/bin/env python3
"""Red-row banner (5 Dec): the banner counts the active red rows that Reconciliation actually shows (the engine saves the
last 25), and says how many exist in total. It must not claim 103 rows when the page lists 25.
Run: HL_LIVE_ENV_FILE=/nonexistent python test_red_banner_count.py"""
import os, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
tmp = Path(tempfile.mkdtemp(prefix="red_banner_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LEADER_NETWORK": "mainnet",
                   "HL_FOLLOWER_NETWORK": "testnet"})
import HL_Copy_App_SSOT as ui
R = []
def check(n, ok, d=""):
    R.append(bool(ok)); print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))

now = int(time.time() * 1000)
state = {"created_at_ms": now, "last_state_write_ms": now, "networks": {"leader": "mainnet", "follower": "testnet"},
         "master_real_orders_enabled": True, "entry_sends_blocked_reason": "", "sender_key_invalid": ""}
rows = [{"intent_id": "i%d" % k, "coin": "BTC", "classification": "ACTIVE_RED"} for k in range(25)]

def banner(total, shown_rows, all_rows=None):
    hard = {"counts": {"ACTIVE_RED": total}, "active_red_rows": shown_rows}
    if all_rows is not None:
        hard["active_red_rows_all"] = all_rows
    integ = {"status": "RED", "available": True, "reasons": ["hard_copy_invariant_red"],
             "counts": {}, "hard_copy_invariant": hard}
    return ui._build_health_summary(state, integ, now)

# B1: 103 red rows, the engine hands over all 103 (active_red_rows_all) and the page lists them all: the banner
# count equals the rows the page lists for ACTIVE_RED, and the page lists every active red
all103 = [{"intent_id": "j%d" % k, "coin": "BTC", "classification": "ACTIVE_RED"} for k in range(103)]
b = banner(103, rows, all103)
listed = [r for r in ui._IC.normalise_rows({"active_red_rows_all": all103}) if r["state"] == "ACTIVE_RED"]
check("B1_BANNER_COUNT_EQUALS_LISTED_ROWS", len(listed) == 103 and "103 active red not yet acknowledged" in b["text"], b["text"])
check("B1_PAGE_LISTS_ALL_ACTIVE_REDS", len(listed) == 103, len(listed))

# B3: 103 red in total but the engine lists only 25: the banner counts the 25 it can name and says 78 more are not listed
b = banner(103, rows)
check("B3_BANNER_NAMES_UNLISTED_REDS", b["level"] == "red" and "25 active red not yet acknowledged, plus 78 more" in b["text"], b["text"])

# B2: every red row is shown: the banner keeps the plain count
b = banner(2, rows[:2])
check("B2_BANNER_PLAIN_COUNT_WHEN_ALL_SHOWN", b["level"] == "red" and b["text"].startswith("Action needed: 2 active red"), b["text"])

# B4: none of the reds are listed on the page, 3 exist: no "0 ... plus 3" wording, name the unlisted rows only
b = banner(3, [])
check("B4_ONLY_UNLISTED_REDS_NAMED", b["level"] == "red" and b["text"] == "Action needed: 3 active red the Reconciliation page does not list", b["text"])

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
if __name__ == "__main__":
    sys.exit(1 if False in R else 0)
