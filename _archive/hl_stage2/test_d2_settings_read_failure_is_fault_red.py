from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def test_corrupt_settings_raise_named_fault(core_module, tmp_path):
    config = tmp_path / "live_config.json"
    config.write_text("{ corrupt json", encoding="utf-8")
    with pytest.raises(RuntimeError, match=r"SETTINGS_UNREADABLE:.*live_config\.json"):
        core_module.ConfigManager(config_path=config)


def test_unreadable_existing_settings_raise_named_fault(core_module, tmp_path):
    config = tmp_path / "live_config.json"
    config.mkdir()
    with pytest.raises(RuntimeError, match=r"SETTINGS_UNREADABLE:.*live_config\.json"):
        core_module.ConfigManager(config_path=config)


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
