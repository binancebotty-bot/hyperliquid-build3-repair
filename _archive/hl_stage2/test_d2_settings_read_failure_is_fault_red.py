from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def test_corrupt_settings_start_degraded_with_named_fault(core_module, tmp_path):
    # Boss ruling 8 Dec: the engine must START (closes-only) on unreadable settings and NAME the fault,
    # instead of refusing to start. The fault name is unchanged: SETTINGS_UNREADABLE.
    config = tmp_path / "live_config.json"
    config.write_text("{ corrupt json", encoding="utf-8")
    cm = core_module.ConfigManager(config_path=config)
    assert "SETTINGS_UNREADABLE" in cm.settings_fault, cm.settings_fault


def test_unreadable_existing_settings_start_degraded_with_named_fault(core_module, tmp_path):
    config = tmp_path / "live_config.json"
    config.mkdir()
    cm = core_module.ConfigManager(config_path=config)
    assert "SETTINGS_UNREADABLE" in cm.settings_fault, cm.settings_fault


def test_absent_settings_default_without_fault(core_module, tmp_path):
    config = tmp_path / "absent_live_config.json"
    cm = core_module.ConfigManager(config_path=config)
    assert cm.config == {"wallets": {}, "global_controls": {}}
    assert cm.send_mode == "OFF"
    assert cm.master_real_orders_enabled is False


@pytest.fixture
def core_module(monkeypatch):
    td = tempfile.mkdtemp(prefix="d2_")
    monkeypatch.setenv("HL_LIVE_AUDIT_DIR", td)
    monkeypatch.setenv("HL_LIVE_ENV_FILE", "/nonexistent")
    monkeypatch.setenv("HL_LEADER_NETWORK", "testnet")
    monkeypatch.setenv("HL_FOLLOWER_NETWORK", "testnet")
    monkeypatch.setenv("HL_LIVE_WS_ENABLED", "0")
    monkeypatch.syspath_prepend(str(HERE))
    import HL_Live_Copy_Service_Core as c
    return c
