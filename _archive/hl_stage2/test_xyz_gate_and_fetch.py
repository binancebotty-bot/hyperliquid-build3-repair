#!/usr/bin/env python3
"""XYZ (HIP-3 dex) positions must reach the ownership gate, reduce-only and close checks, and an XYZ fetch
with no size field must count as unverified (None), not as a successful empty read.

Run: python -m pytest -q test_xyz_gate_and_fetch.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.update({"HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(prefix="xyzgate_"), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_WS_ENABLED": "0"})
import HL_Live_Copy_Service_Core as c  # noqa: E402


def _write_snapshot(tmp_path, payload):
    p = tmp_path / "exchange_snapshot.json"
    p.write_text(json.dumps(payload), encoding="utf-8")
    return p


def test_persisted_exchange_positions_includes_xyz_from_positions_by_coin(tmp_path, monkeypatch):
    # Raw clearinghouseState has no XYZ entries; the XYZ value only lives in positions_by_coin.
    snap = _write_snapshot(tmp_path, {
        "raw": {"assetPositions": [{"position": {"coin": "ETH", "szi": "1.0"}}]},
        "positions_by_coin": {"ETH": 1.0, "XYZ:PLTR": 2.5},
        "xyz_read_ok": True,
    })
    monkeypatch.setattr(c, "EXCHANGE_ACCOUNT_SNAPSHOT_FILE", snap)
    positions, reason = c.SenderGateway._persisted_exchange_positions()
    assert reason == ""
    assert positions.get(c.canonical_coin_key("ETH")) == 1.0
    assert positions.get(c.canonical_coin_key("XYZ:PLTR")) == 2.5, positions


def test_failed_xyz_read_does_not_overlay_stale_xyz_estimate(tmp_path, monkeypatch):
    # Closes are sacred: when the XYZ read failed, a stale XYZ estimate must not reach the gate as an exchange size,
    # or an owned reduce/exit would be refused as unexplained. Entries stay amber via the reconcile risk flag.
    snap = _write_snapshot(tmp_path, {
        "raw": {"assetPositions": [{"position": {"coin": "ETH", "szi": "1.0"}}]},
        "positions_by_coin": {"ETH": 1.0, "XYZ:PLTR": 9.0},
        "xyz_read_ok": False,
    })
    monkeypatch.setattr(c, "EXCHANGE_ACCOUNT_SNAPSHOT_FILE", snap)
    positions, reason = c.SenderGateway._persisted_exchange_positions()
    assert reason == ""
    assert c.canonical_coin_key("XYZ:PLTR") not in positions, positions
    assert positions.get(c.canonical_coin_key("ETH")) == 1.0


def test_persisted_exchange_positions_xyz_close_to_flat_is_seen(tmp_path, monkeypatch):
    # An owned XYZ coin that has gone flat must read as 0 (no stale XYZ size left in the gate view).
    snap = _write_snapshot(tmp_path, {
        "raw": {"assetPositions": []},
        "positions_by_coin": {"XYZ:ORCL": 0.0},
    })
    monkeypatch.setattr(c, "EXCHANGE_ACCOUNT_SNAPSHOT_FILE", snap)
    positions, _ = c.SenderGateway._persisted_exchange_positions()
    assert abs(positions.get(c.canonical_coin_key("XYZ:ORCL"), 0.0)) <= c.POSITION_EPSILON


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_xyz_fetch_without_size_field_is_unverified(monkeypatch):
    # An XYZ entry with neither szi nor signed_size cannot be verified: the read must be None (amber), not {}.
    payload = {"assetPositions": [{"position": {"coin": "PLTR"}}]}
    monkeypatch.setattr(c.requests, "post", lambda *a, **k: _FakeResponse(payload))
    assert c._fetch_xyz_dex_positions() is None


def test_xyz_fetch_with_size_field_still_parses(monkeypatch):
    payload = {"assetPositions": [{"position": {"coin": "PLTR", "szi": "3.0"}}]}
    monkeypatch.setattr(c.requests, "post", lambda *a, **k: _FakeResponse(payload))
    got = c._fetch_xyz_dex_positions()
    assert got == {c.canonical_coin_key("XYZ:PLTR"): 3.0}, got
