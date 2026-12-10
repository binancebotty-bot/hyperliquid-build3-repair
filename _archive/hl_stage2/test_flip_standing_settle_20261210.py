"""Red-first tests for Dash's static review of f9e0b887 (PR #8 comment 7577534797), items 1 and 2.

Run one test per process: pytest test_flip_standing_settle_20261210.py::<name>
No network: exchange truth and staleness are stubbed. Audit and reserve files are temp.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="flip_standing_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_CONFIG_FILE": str(TMP / "live-config.json"),
    "HL_LIVE_ENV_FILE": str(TMP / "missing.env"), "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
})
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as c  # noqa: E402


def test_flip_open_ready_reads_exchange_truth_through_the_sender(monkeypatch):
    """Item 1: LiveCopyCore must not call SenderGateway's staticmethod on itself. The readiness check has to
    reach exchange truth through the sender, the same way the rest of the core does."""
    monkeypatch.setattr(c, "stale_snapshot_replay_reason", lambda _fill: "")
    sender = SimpleNamespace(_persisted_exchange_positions=lambda: ({}, ""))
    stub = SimpleNamespace(sender=sender, _flip_close_settled=lambda _i: True)
    intent = SimpleNamespace(fill=SimpleNamespace())
    # Current code calls self._persisted_exchange_positions(), which LiveCopyCore does not have: AttributeError.
    assert c.LiveCopyCore._flip_open_ready(stub, intent) is True


def test_cancelled_standing_close_keeps_protection_for_unbooked_fill(tmp_path):
    """Item 2: a cancelled standing close that proved an unbooked fill of 0.4 must keep 0.4 reserved until it is
    booked. Settling with final_size=0.0 drops the whole reservation and the unbooked fill is unprotected."""
    led = c.ManualLedger(tmp_path / "reserve.json")
    assert led.reserve_close("sleeve-1", "intent-1", 1.0, 1.0) == 1.0
    filled = 0.4
    # The standing-close cancel path must settle with the proved unbooked size, not zero.
    led.settle_close("intent-1", final_size=filled)
    held = led._close_reserved().get("intent-1")
    assert held is not None and abs(held["size"] - filled) < 1e-9, held
    led.settle_close("intent-1", booked=filled)
    assert "intent-1" not in led._close_reserved()
