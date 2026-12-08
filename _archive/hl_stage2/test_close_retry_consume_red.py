"""Regression checks for append-only close-retry consumption."""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = tempfile.mkdtemp(prefix="close_retry_consume_")
os.environ.update({
    "HL_LIVE_AUDIT_DIR": TMP,
    "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LIVE_MOCK_SEND": "1",
    "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
})
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as engine

WALLET = "0x" + "a" * 40
COIN = "KPEPE"
INTENT_ID = "retry-1"
RETRY = {
    "terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED",
    "intent_id": INTENT_ID,
    "leader_wallet": WALLET,
    "coin": COIN,
    "side": "SELL",
    "created_at_ms": "1765090000000",
}
RETRIES = [RETRY, {**RETRY, "intent_id": "retry-2"}]
FILL = {
    "leader_wallet": WALLET,
    "coin": COIN,
    "side": "SELL",
    "created_at_ms": "1765091000000",
    "exchange_order_id": "66696528361",
    "ledger_action": "CLOSED",
}


class FakeAudit:
    def __init__(self):
        self.rows = []

    def append_reconciliation(self, *args, **kwargs):
        self.rows.append((args, kwargs))


def make_sender(sleeve=0.0, exchange=0.0):
    sender = object.__new__(engine.SenderGateway)
    sender.ledger = SimpleNamespace(
        wallet_coin_position=lambda _wallet, _coin: sleeve,
        coin_net=lambda _coin: 0.0,
    )
    sender._fresh_exchange_net = lambda _coin: exchange
    sender.audit = FakeAudit()
    return sender


def consume(monkeypatch_sender, rows=None, fills=None, reconciliation=None):
    original_recovery = engine.send_attempt_recovery_rows
    original_fills = engine.read_csv_rows
    original_audit = engine.iter_audit_history
    engine.send_attempt_recovery_rows = lambda: list(rows if rows is not None else RETRIES)
    engine.read_csv_rows = lambda _path: list(fills if fills is not None else [FILL])
    engine.iter_audit_history = lambda _path: list(reconciliation or [])
    try:
        monkeypatch_sender._consume_close_retry_rows()
    finally:
        engine.send_attempt_recovery_rows = original_recovery
        engine.read_csv_rows = original_fills
        engine.iter_audit_history = original_audit


def check(name, assertion):
    global failed
    try:
        assertion()
        print(f"RESULT::{name}_PASS")
    except Exception as exc:
        failed += 1
        print(f"RESULT::{name}_FAIL: {type(exc).__name__}: {exc}")


def flat_later_fill_appends_one_consumer_per_retry():
    sender = make_sender()
    consume(sender, reconciliation=RETRIES)  # TRIAGE 12-08: engine reads retries from reconciliation.csv (d8faea07)
    rows = [row for _args, row in sender.audit.rows if row.get("action") == "CLOSE_RETRY_CONSUMED"]
    assert len(rows) == len(RETRIES), f"expected one consumer row per retry, got {len(rows)}"
    assert {row.get("intent_id") for row in rows} == {"retry-1", "retry-2"}, rows
    for row in rows:
        assert f"consumes_intent_id={row['intent_id']}" in row.get("notes", ""), row
        assert row.get("terminal_state") == "CLOSE_RETRY_CONSUMED", row
        assert "66696528361" in row.get("notes", ""), row


def nonflat_sleeve_appends_none():
    sender = make_sender(sleeve=0.25)
    consume(sender)
    assert sender.audit.rows == [], f"non-flat sleeve was consumed: {sender.audit.rows}"


def second_run_appends_nothing():
    sender = make_sender()
    consume(sender, reconciliation=RETRIES)  # TRIAGE 12-08: same seam fix
    consumers = [{"action": "CLOSE_RETRY_CONSUMED", "terminal_state": "CLOSE_RETRY_CONSUMED",
                  "intent_id": retry["intent_id"]} for retry in RETRIES]
    consume(sender, reconciliation=consumers)
    rows = [row for _args, row in sender.audit.rows if row.get("action") == "CLOSE_RETRY_CONSUMED"]
    assert len(rows) == len(RETRIES), f"second run duplicated consumer row: {rows}"


failed = 0
check("FLAT_LATER_FILL_APPENDS_ONE_CONSUMER", flat_later_fill_appends_one_consumer_per_retry)
check("NONFLAT_SLEEVE_APPENDS_NONE", nonflat_sleeve_appends_none)
check("SECOND_RUN_APPENDS_NOTHING", second_run_appends_nothing)
print(f"TOTAL=3 FAILED={failed}")
sys.exit(1 if failed else 0)
