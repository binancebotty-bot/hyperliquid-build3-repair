#!/usr/bin/env python3
"""A reconciliation row is written once per STATE TRANSITION, not once per observation.

Measured on the live ledger: 15,107 of 15,269 rows were repeats, with five intents carrying 2,990 identical
OWNERSHIP_GATE rows each - one every ~5 s, i.e. once per engine cycle, because the gate re-observes an unchanged
state and re-appended it. The state is the event; the cycles are not.

The hard direction is the opposite one: a state that ARRIVES AGAIN after changing must still be recorded. An
intent blocked, then resolved, then blocked again is three facts, and the third must not vanish behind the first.
"""
import csv
import os
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
R = []


def check(n, ok, d=""):
    R.append(bool(ok))
    print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))


def main():
    TMP = Path(tempfile.mkdtemp(prefix="recon_dedup_"))
    os.environ.update({"HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_WS_ENABLED": "0",
                       "HL_LIVE_LIQ_PARITY": "0", "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet"})
    import HL_Live_Copy_Service_Core as core

    def rows():
        p = core.RECONCILIATION_CSV
        if not p.exists():
            return []
        return list(csv.DictReader(open(p, newline="", encoding="utf-8")))

    ST = "OWNERSHIP_GATE_NO_MATCHING_WALLET_SLEEVE"
    w = core.AuditLogWriter()

    for _ in range(5):
        w.append_reconciliation("OWNERSHIP_GATE", ST, intent_id="intent-A", coin="LIT", terminal_state=ST)
    check("SAME_STATE_WRITTEN_ONCE", len(rows()) == 1, "rows=%d" % len(rows()))

    r0 = rows()[0] if rows() else {}
    check("FIRST_OCCURRENCE_KEPT", r0.get("intent_id") == "intent-A" and r0.get("event") == "OWNERSHIP_GATE"
          and r0.get("terminal_state") == ST, r0)

    w.append_reconciliation("OWNERSHIP_GATE", "OWNERSHIP_GATE_RESOLVED", intent_id="intent-A", coin="LIT",
                            terminal_state="OWNERSHIP_GATE_RESOLVED")
    check("STATE_CHANGE_APPENDS", len(rows()) == 2, "rows=%d" % len(rows()))

    # THE RECURRENCE: blocked -> resolved -> blocked again. Three facts, three rows.
    w.append_reconciliation("OWNERSHIP_GATE", ST, intent_id="intent-A", coin="LIT", terminal_state=ST)
    check("STATE_RECURRENCE_APPENDS", len(rows()) == 3, "rows=%d" % len(rows()))
    check("RECURRENCE_KEEPS_ORDER",
          [r["status"] for r in rows()] == ["OWNERSHIP_GATE_NO_MATCHING_WALLET_SLEEVE", "OWNERSHIP_GATE_RESOLVED",
                                            "OWNERSHIP_GATE_NO_MATCHING_WALLET_SLEEVE"],
          [r["status"] for r in rows()])

    w.append_reconciliation("OWNERSHIP_GATE", ST, intent_id="intent-B", coin="LIT", terminal_state=ST)
    check("DIFFERENT_INTENT_APPENDS", len(rows()) == 4, "rows=%d" % len(rows()))

    w.append_reconciliation("RECONCILE", "NO_INTENT_ROW")
    w.append_reconciliation("RECONCILE", "NO_INTENT_ROW")
    check("NO_IDENTITY_NOT_DEDUPED", len(rows()) == 6, "rows=%d" % len(rows()))

    # A restart is a NEW RUN: re-asserting a standing state is legitimate (the alert must survive a restart), so the
    # first occurrence in the new run is written again. Within a run, repeats are still collapsed.
    core._RECON_LAST_STATE["path"] = None
    core._RECON_LAST_STATE["last"] = {}
    w2 = core.AuditLogWriter()
    w2.append_reconciliation("OWNERSHIP_GATE", ST, intent_id="intent-A", coin="LIT", terminal_state=ST)
    check("RESTART_REEMITS_FIRST_OCCURRENCE", len(rows()) == 7, "rows=%d" % len(rows()))

    w2.append_reconciliation("GATE_RACE", "GATE_RACE_STATE", intent_id="intent-D", coin="XRP",
                             terminal_state="GATE_RACE_STATE")
    check("RESTART_STILL_APPENDS_NEW_STATE", len(rows()) == 8, "rows=%d" % len(rows()))

    # CONCURRENCY: eight threads hammering the SAME state must produce exactly one row, not eight.
    before = len(rows())
    errs = []

    def hammer():
        try:
            for _ in range(20):
                w2.append_reconciliation("OWNERSHIP_GATE", ST, intent_id="intent-C", coin="SOL", terminal_state=ST)
        except Exception as exc:  # surfaced, not swallowed
            errs.append(repr(exc))

    ts = [threading.Thread(target=hammer) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    added = len(rows()) - before
    check("CONCURRENT_SAME_STATE_WRITES_ONCE", added == 1 and not errs, "added=%d errs=%s" % (added, errs[:2]))

    # CONCURRENCY ACROSS DIFFERENT STATES: two threads claiming different states for one intent must not leave the
    # cache disagreeing with the ledger, or a later genuine transition looks like a repeat and is suppressed.
    w3 = core.AuditLogWriter()
    w3.append_reconciliation("OWNERSHIP_GATE", "S1", intent_id="intent-E", coin="ADA", terminal_state="S1")

    def race(state):
        w3.append_reconciliation("OWNERSHIP_GATE", state, intent_id="intent-E", coin="ADA", terminal_state=state)

    t1 = threading.Thread(target=race, args=("S2",))
    t2 = threading.Thread(target=race, args=("S3",))
    t1.start(); t2.start(); t1.join(); t2.join()
    e_rows = [r for r in rows() if r.get("intent_id") == "intent-E"]
    last_in_file = e_rows[-1]["status"]
    cached = core._RECON_LAST_STATE["last"].get("intent-E")
    cached_status = cached[1] if isinstance(cached, tuple) else cached
    check("CACHE_AGREES_WITH_LEDGER_AFTER_RACE", cached_status == last_in_file,
          {"cached": cached_status, "last_in_file": last_in_file})
    before_e = len(e_rows)
    other = "S2" if last_in_file == "S3" else "S3"
    w3.append_reconciliation("OWNERSHIP_GATE", other, intent_id="intent-E", coin="ADA", terminal_state=other)
    after_e = len([r for r in rows() if r.get("intent_id") == "intent-E"])
    check("TRANSITION_NOT_SUPPRESSED_AFTER_RACE", after_e == before_e + 1, {"before": before_e, "after": after_e,
                                                                           "wrote": other, "last": last_in_file})

    # TWO COINS, ONE INTENT: a gate row is a statement about one coin, so the second must not vanish behind the first.
    w4 = core.AuditLogWriter()
    before_coin = len(rows())
    w4.append_reconciliation("OWNERSHIP_GATE", ST, intent_id="intent-F", coin="BTC", terminal_state=ST)
    w4.append_reconciliation("OWNERSHIP_GATE", ST, intent_id="intent-F", coin="ETH", terminal_state=ST)
    check("DIFFERENT_COIN_IS_A_DIFFERENT_FACT", len(rows()) - before_coin == 2, len(rows()) - before_coin)

    print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
    return 1 if R.count(False) else 0


if __name__ == "__main__":
    sys.exit(main())
