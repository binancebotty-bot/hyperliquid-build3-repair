"""Red-first proof for critical close failures reaching the banner and integrity list."""
from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
_IMPORT_AUDIT = Path(tempfile.mkdtemp(prefix="critical_close_alert_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(_IMPORT_AUDIT),
    "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_ENV_FILE": str(_IMPORT_AUDIT / "no-env-file"),
    "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_HOT_SEND_WORKERS": "2",
})

import HL_Copy_App_SSOT as app  # noqa: E402


def _critical_close_row(state: str = "EXIT_RECOVERY_REQUIRED") -> dict:
    now_ms = int(time.time() * 1000)
    return {
        "created_at_ms": now_ms,
        "intent_id": "close-intent-critical-1",
        "event": "SEND_TERMINAL",
        "status": state,
        "terminal_state": state,
        "action": "CLOSE",
        "coin": "BTC",
        "leader_wallet": "0x" + "1" * 40,
        "reject_category": "ORDER_REJECTED",
    }


def _write_reconciliation(path: Path, rows: list[dict]) -> None:
    fields = sorted({key for row in rows for key in row})
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _healthy_integrity() -> dict:
    return {
        "status": "GREEN",
        "available": True,
        "reasons": [],
        "counts": {},
        "hard_copy_invariant": {"counts": {}, "active_red_rows": []},
    }


def test_critical_close_failure_is_listed_as_active_red(monkeypatch, tmp_path):
    row = _critical_close_row()
    reconciliation = tmp_path / "reconciliation.csv"
    _write_reconciliation(reconciliation, [row])
    monkeypatch.setattr(app, "LIVE_COPY_RECONCILIATION_CSV", reconciliation)
    monkeypatch.setattr(app, "LIVE_COPY_INTEGRITY_STATUS_FILE", tmp_path / "integrity.json")
    monkeypatch.setattr(app, "INTEGRITY_CLEAR_AUDIT_FILE", tmp_path / "clears.jsonl")
    monkeypatch.setattr(app, "load_json", lambda path, default=None: _healthy_integrity())

    response = app.get_integrity_rows()
    payload = json.loads(response.body)
    assert payload["active_unacked_count"] >= 1, payload
    assert any(r["state"] == "ACTIVE_RED" for r in payload["rows"]), payload


def test_critical_close_failure_cannot_leave_banner_green_with_empty_integrity(monkeypatch):
    now_ms = int(time.time() * 1000)
    row = _critical_close_row()
    state = {"last_state_write_ms": now_ms, "created_at_ms": now_ms,
             "started_at_ms": now_ms - 60_000, "networks": {}}
    health = app._build_health_summary(state, _healthy_integrity(), now_ms=now_ms,
                                       reconciliation_rows=[row])
    assert health["level"] == "red", health


def test_slow_send_path_for_rejected_close_is_red():
    now_ms = int(time.time() * 1000)
    slow = _critical_close_row("SLOW_SEND_PATH")
    slow.update({"event": "SEND_LATENCY_WARN", "action": "AUDIT_ONLY", "terminal_state": ""})
    rejected = dict(slow, event="SEND_TERMINAL", status="ORDER_REJECTED",
                    terminal_state="ORDER_REJECTED", action="CLOSE")
    state = {"last_state_write_ms": now_ms, "created_at_ms": now_ms,
             "started_at_ms": now_ms - 60_000, "networks": {}}
    health = app._build_health_summary(state, _healthy_integrity(), now_ms=now_ms,
                                       reconciliation_rows=[slow, rejected])
    assert health["level"] == "red", health


def test_recovered_close_failure_clears_from_banner():
    now_ms = int(time.time() * 1000)
    failed = _critical_close_row()
    recovered = dict(failed, status="EXIT_RECOVERY_QUEUED", terminal_state="EXIT_RECOVERY_ACTIVE",
                     created_at_ms=now_ms + 1)
    state = {"last_state_write_ms": now_ms, "created_at_ms": now_ms,
             "started_at_ms": now_ms - 60_000, "networks": {}}
    health = app._build_health_summary(state, _healthy_integrity(), now_ms=now_ms,
                                       reconciliation_rows=[failed, recovered])
    assert health["level"] == "green", health


def test_no_sleeve_close_failure_stays_silent(monkeypatch):
    now_ms = int(time.time() * 1000)
    row = _critical_close_row()
    row.update({"intent_id": "ownership-gate-close", "action": "OWNERSHIP_GATE",
                "reject_category": "OWNERSHIP_CONTRACT_BLOCK",
                "status": "OWNERSHIP_CONTRACT_BLOCK",
                "terminal_state": "OWNERSHIP_CONTRACT_BLOCK"})
    state = {"last_state_write_ms": now_ms, "created_at_ms": now_ms,
             "started_at_ms": now_ms - 60_000, "networks": {}}
    integrity = _healthy_integrity()
    integrity["counts"]["close_reject_or_recovery_required"] = 1
    integrity["hard_copy_invariant"]["counts"]["MANUAL_EXIT_RECOVERY_REQUIRED"] = 1
    health = app._build_health_summary(state, integrity, now_ms=now_ms,
                                       reconciliation_rows=[row])
    assert health["level"] == "green", health
