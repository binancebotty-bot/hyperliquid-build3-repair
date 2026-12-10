"""Contract tests for red-banner delivery through the engine monitor."""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import pytest

WATCHDOG = Path(__file__).resolve().parents[2] / "watchdog"
sys.path.insert(0, str(WATCHDOG))

import run_watchdog


def test_red_fault_is_sent_once_until_it_clears(tmp_path, monkeypatch):
    """Use a stub sender: no Telegram credentials or network are involved."""
    audit = tmp_path / "audit"
    (audit / "append_only").mkdir(parents=True)
    (audit / "exchange_account_snapshot.json").write_text(
        json.dumps({"created_at": "2020-01-01T00:00:00+00:00", "spot_usdc_read_ok": True}),
        encoding="utf-8",
    )
    (audit / "append_only" / "reconciliation.csv").write_text("terminal_state\n", encoding="utf-8")
    env_file = tmp_path / "testnet.env"
    # Harness (12-10): the watchdog requires these names (dummy values, never real): an empty env file adds its own fault.
    env_file.write_text("HL_TESTNET_ACCOUNT_ADDRESS=0x" + "0" * 39 + "1\nHL_TESTNET_AGENT_PRIVATE_KEY=dummy-test-value\n", encoding="utf-8")
    sent = []
    # write_once counts an alert as delivered only when the sender returns True (a real send confirms it).
    def sender(message):
        sent.append(message)
        return True
    now = dt.datetime(2026, 12, 9, tzinfo=dt.timezone.utc)

    run_watchdog.write_once(audit, now, env_file, alert_sender=sender)
    run_watchdog.write_once(audit, now + dt.timedelta(seconds=30), env_file, alert_sender=sender)
    assert len(sent) == 1, "the same open red fault should notify once"

    (audit / "exchange_account_snapshot.json").write_text(
        json.dumps({"created_at": now.isoformat(), "spot_usdc_read_ok": True}), encoding="utf-8"
    )
    run_watchdog.write_once(audit, now + dt.timedelta(seconds=60), env_file, alert_sender=sender)
    (audit / "exchange_account_snapshot.json").write_text(
        json.dumps({"created_at": "2020-01-01T00:00:00+00:00", "spot_usdc_read_ok": True}),
        encoding="utf-8",
    )
    run_watchdog.write_once(audit, now + dt.timedelta(seconds=90), env_file, alert_sender=sender)
    assert len(sent) == 2, "a recovered fault that reopens should notify again"
