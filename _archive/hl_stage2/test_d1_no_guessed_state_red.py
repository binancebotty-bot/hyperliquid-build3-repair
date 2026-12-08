from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent

@pytest.fixture
def core(monkeypatch):
    td = tempfile.mkdtemp(prefix="d1_")
    monkeypatch.setenv("HL_LIVE_AUDIT_DIR", td)
    monkeypatch.setenv("HL_LIVE_ENV_FILE", "/nonexistent")
    monkeypatch.setenv("HL_LEADER_NETWORK", "testnet")
    monkeypatch.setenv("HL_FOLLOWER_NETWORK", "testnet")
    monkeypatch.setenv("HL_LIVE_WS_ENABLED", "0")
    monkeypatch.syspath_prepend(str(HERE))
    import HL_Live_Copy_Service_Core as c
    return c

def test_failed_follower_dex_enumeration_records_named_block_and_returns_no_guessed_scope(core, monkeypatch):
    core._FOLLOWER_DEX_NAMES.update({"names": None, "ms": 0})
    core._LEARNED_DEXES.clear()
    monkeypatch.setattr(core._XNET, "list_perp_dexes", lambda **_k: {"ok": False, "status": "DEX_ENUM_UNAVAILABLE", "detail": "injected"})
    assert core.follower_dex_scope() == []
    assert core._follower_dex_names() is None
    # The named fail-closed status is consumed at the engine's entry gate; no fallback list is accepted.
    assert core.follower_dex_scope() == []


def test_failed_follower_exchange_snapshot_is_named_and_not_used_to_build_exposure(core, monkeypatch):
    wallet = "0x" + "c" * 40
    core.USER_WALLET = wallet
    core._FOLLOWER_DEX_NAMES.update({"names": {"xyz"}, "ms": core.utc_now_ms()})
    monkeypatch.setattr(core._XNET, "master_exposure", lambda *_a, **_k: {"ok": False, "status": "SNAPSHOT_UNAVAILABLE", "detail": "injected"})
    builder = core.IntentBuilder(core.ConfigManager(), core.ManualLedger())
    result = builder.follower_exposure()
    assert result["ok"] is False
    assert result["status"] == "SNAPSHOT_UNAVAILABLE"
    assert "by_coin" not in result and "total_usd" not in result
    assert builder.follower_exposure()["status"] == "SNAPSHOT_UNAVAILABLE"
