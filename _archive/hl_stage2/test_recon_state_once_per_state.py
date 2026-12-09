#!/usr/bin/env python3
"""A reconciliation row is written once per STATE, not once per observation.

Measured on the live ledger: 15,107 of 15,269 rows were repeats, and five intents carried 2,990 identical
OWNERSHIP_GATE rows each - one every ~5 s, i.e. once per engine cycle, because the gate re-observes an unchanged
state and re-appended it. The state is the event; the cycles are not.
"""
import csv
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="recon_dedup_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_WS_ENABLED": "0",
                   "HL_LIVE_LIQ_PARITY": "0", "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet"})
sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as core

R = []


def check(n, ok, d=""):
    R.append(bool(ok))
    print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))


def rows():
    p = core.RECONCILIATION_CSV
    if not p.exists():
        return []
    return list(csv.DictReader(open(p, newline="", encoding="utf-8")))


ST = "OWNERSHIP_GATE_NO_MATCHING_WALLET_SLEEVE"
w = core.AuditLogWriter()

# 1. Re-observing the same state five times writes ONE row.
for _ in range(5):
    w.append_reconciliation("OWNERSHIP_GATE", ST, intent_id="intent-A", coin="LIT", terminal_state=ST)
check("SAME_STATE_WRITTEN_ONCE", len(rows()) == 1, "rows=%d" % len(rows()))

# 2. The first occurrence is preserved, in full - not just counted.
r0 = rows()[0] if rows() else {}
check("FIRST_OCCURRENCE_KEPT", r0.get("intent_id") == "intent-A" and r0.get("event") == "OWNERSHIP_GATE"
      and r0.get("terminal_state") == ST, r0)

# 3. A real transition still appends. Dedupe must never hide a state change.
w.append_reconciliation("OWNERSHIP_GATE", "OWNERSHIP_GATE_RESOLVED", intent_id="intent-A", coin="LIT",
                        terminal_state="OWNERSHIP_GATE_RESOLVED")
check("STATE_CHANGE_APPENDS", len(rows()) == 2, "rows=%d" % len(rows()))

# 4. A different intent in the same state appends - dedupe is per intent, not global.
w.append_reconciliation("OWNERSHIP_GATE", ST, intent_id="intent-B", coin="LIT", terminal_state=ST)
check("DIFFERENT_INTENT_APPENDS", len(rows()) == 3, "rows=%d" % len(rows()))

# 5. Rows with no intent identity are never deduped (nothing to identify them by).
w.append_reconciliation("RECONCILE", "NO_INTENT_ROW")
w.append_reconciliation("RECONCILE", "NO_INTENT_ROW")
check("NO_IDENTITY_NOT_DEDUPED", len(rows()) == 5, "rows=%d" % len(rows()))

# 6. Restart: a fresh writer with an empty in-memory cache must hydrate from the ledger and still refuse the repeat.
core._RECON_SEEN_STATE["path"] = None
core._RECON_SEEN_STATE["keys"] = set()
w2 = core.AuditLogWriter()
w2.append_reconciliation("OWNERSHIP_GATE", ST, intent_id="intent-A", coin="LIT", terminal_state=ST)
check("RESTART_HYDRATES_AND_SUPPRESSES", len(rows()) == 5, "rows=%d" % len(rows()))

# 7. After a restart, a genuinely NEW state still lands.
w2.append_reconciliation("OWNERSHIP_GATE", "OWNERSHIP_GATE_RESOLVED_AGAIN", intent_id="intent-A", coin="LIT",
                         terminal_state="OWNERSHIP_GATE_RESOLVED_AGAIN")
check("RESTART_STILL_APPENDS_NEW_STATE", len(rows()) == 6, "rows=%d" % len(rows()))

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
sys.exit(1 if R.count(False) else 0)
