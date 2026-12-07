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

    retry_row = {
        "intent_id": "retry-send", "terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED",
        "coin": "ZRETRY", "side": "SELL", "leader_fill_id": "retry-leader-send",
        "leader_wallet": "0x" + "a" * 40, "leader_fill_timestamp_ms": str(now - 10),
        "created_at_ms": str(now - 10), "copy_size": "1", "copy_notional": "10",
        "limit_price": "10", "wallet_position_before": "1", "coin_net_before": "1",
        "sleeve_id": "retry-sleeve", "position_id": "retry-position", "reduce_only_sent": "True",
    }
    rows[:] = [retry_row]
    old_delay = os.environ.get("HL_LIVE_CLOSE_RETRY_INTERVAL_MS")
    os.environ["HL_LIVE_CLOSE_RETRY_INTERVAL_MS"] = "1"
    c.ensure_csv_header(c.SEND_ATTEMPTS_CSV, c.SEND_ATTEMPT_FIELDS)
    audit = c.AuditLogWriter()

    class MockSender:
        def send_if_allowed(self, intent, _entry_block_reason):
            audit.append_send_attempt({
                "created_at_ms": c.utc_now_ms(), "attempt_id": "mock-retry-send",
                "intent_id": intent.intent_id, "leader_fill_id": intent.fill.leader_fill_id,
                "leader_wallet": intent.fill.leader_wallet, "coin": intent.fill.coin,
                "side": intent.copy_side, "status": "MOCK_ORDER_SENT",
                "terminal_state": "MOCK_ORDER_SENT", "exchange_order_id": "mock-retry-oid",
                "copy_size": intent.copy_size, "limit_price": intent.fill.price,
            })
            return True, "MOCK_ORDER_SENT"

    core = object.__new__(c.LiveCopyCore)
    core.matcher = matcher
    core.audit = audit
    core.sender = MockSender()
    try:
        retried = core._retry_close_recovery_rows()
        sent_rows = [r for r in c.read_csv_rows(c.SEND_ATTEMPTS_CSV)
                     if r.get("intent_id") == "retry-send" and r.get("status") == "MOCK_ORDER_SENT"]
        check("TIMED_RETRY_REACHES_MOCK_SENDER_AND_WRITES_SENT_ROW",
              retried == 1 and len(sent_rows) == 1,
              f"retried={retried} sent_rows={len(sent_rows)}")
    finally:
        if old_delay is None:
            os.environ.pop("HL_LIVE_CLOSE_RETRY_INTERVAL_MS", None)
        else:
            os.environ["HL_LIVE_CLOSE_RETRY_INTERVAL_MS"] = old_delay
finally:
    c.send_attempt_recovery_rows = old_rows

failed = [name for name, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
raise SystemExit(1 if failed else 0)
