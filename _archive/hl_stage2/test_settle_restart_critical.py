"""Restart-critical settlement invariants for close reservations."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="settle_restart_critical_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(TMP),
    "HL_LIVE_CONFIG_FILE": str(TMP / "live-config.json"),
    "HL_LIVE_ENV_FILE": str(TMP / "missing.env"),
    "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_WS_ENABLED": "0",
    "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
})
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as c  # noqa: E402


def _send_with_status(ledger, status, result):
    intent_id = "intent-1"
    assert ledger.reserve_close("wallet|BTC", intent_id, 1.0, 1.0) == 1.0
    owner = SimpleNamespace(ledger=ledger)
    send = lambda *_args: (True, status, result)
    wrapped = c._settles_close_reservation(send)
    wrapped(owner, SimpleNamespace(intent_id=intent_id))
    return ledger


def test_set001_ack_is_not_settlement_for_resting_order():
    """SET-001: a successful API ACK for a still-resting order keeps its reservation."""
    ledger = c.ManualLedger(path=TMP / "set001.json")
    _send_with_status(ledger, "ORDER_RESTING", {"exchange_called": True, "oid": "42"})

    assert ledger.reserve_close("wallet|BTC", "next-close", 1.0, 1.0) == 0.0


def test_set003_terminal_reject_status_alone_does_not_clear_reservation():
    """SET-003: clear after reject needs exchange-derived terminal and all-scope no-fill evidence."""
    ledger = c.ManualLedger(path=TMP / "set003.json")
    _send_with_status(ledger, "ORDER_REJECTED", {
        "exchange_called": True,
        "exchange_response": {"status": "ok"},
        "oid": "42",
    })

    assert ledger.reserve_close("wallet|BTC", "next-close", 1.0, 1.0) == 0.0

    proved = c.ManualLedger(path=TMP / "set003-proved.json")
    _send_with_status(proved, "ORDER_REJECTED", {
        "exchange_called": True,
        "oid": "43",
        "settlement_evidence": {
            "terminal_reject": True,
            "no_fill_proved": True,
            "oid_accepted": False,
        },
    })
    assert proved.reserve_close("wallet|BTC", "next-close", 1.0, 1.0) == 1.0
