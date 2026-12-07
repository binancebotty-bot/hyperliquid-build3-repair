"""Timed close retry row matching; network-free regression tests.

Run from this directory with a local Python 3 interpreter:
    HL_LIVE_ENV_FILE=/nonexistent python -u test_core_timed_close_retry.py
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.update({
    "HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(prefix="timed_close_retry_"),
    "HL_LIVE_ENV_FILE": "/nonexistent",
})
sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as c

R = []


def check(name, ok, detail=""):
    R.append((name, bool(ok)))
    print("RESULT::%s_%s%s" % (name, "PASS" if ok else "FAIL", (" | " + detail) if detail and not ok else ""))


now = c.utc_now_ms()
rows = [
    {"intent_id": "retry-engine", "terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED",
     "coin": "ZRETRY", "side": "SELL", "leader_fill_id": "retry-leader-1",
     "leader_fill_timestamp_ms": str(now), "copy_size": "2"},
    {"intent_id": "retry-sdk", "terminal_state": "EXIT_RECOVERY_PENDING_SDK_RETRY",
     "coin": "ZRETRY", "side": "SELL", "leader_fill_id": "retry-leader-2",
     "leader_fill_timestamp_ms": str(now + 1), "copy_size": "2"},
]
old_rows = c.send_attempt_recovery_rows
c.send_attempt_recovery_rows = lambda: list(rows)
matcher = c.CopyFillMatcher(c.ManualLedger(path=Path(os.environ["HL_LIVE_AUDIT_DIR"]) / "ledger.json"), c.AuditLogWriter())
try:
    matched = matcher._missed_exit_recovery_candidates({
        "coin": "ZRETRY", "side": "SELL", "size": 1, "timestamp_ms": now,
        "leader_fill_id": "retry-leader-1",
    })
    check("ENGINE_AND_SDK_RETRY_ROWS_ELIGIBLE",
          {r.get("intent_id") for r in matched} == {"retry-engine", "retry-sdk"},
          str([r.get("intent_id") for r in matched]))

    rows[:] = [{
        "intent_id": "unrelated-retry", "terminal_state": "EXIT_RECOVERY_REQUIRED",
        "coin": "ZRETRY", "side": "SELL", "leader_fill_id": "different-leader-fill",
        "leader_fill_timestamp_ms": str(now), "copy_size": "2",
    }]
    unrelated = matcher._missed_exit_recovery_candidates({
        "coin": "ZRETRY", "side": "SELL", "size": 1, "timestamp_ms": now,
        "leader_fill_id": "retry-leader-1",
    })
    check("UNRELATED_SAME_SIDE_FILL_NOT_MATCHED", not unrelated,
          str([r.get("intent_id") for r in unrelated]))
finally:
    c.send_attempt_recovery_rows = old_rows

failed = [name for name, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
raise SystemExit(1 if failed else 0)
