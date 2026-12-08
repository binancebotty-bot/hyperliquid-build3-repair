from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent

@pytest.mark.parametrize("bad_content", ["{ corrupt json", None])
def test_unreadable_or_corrupt_settings_are_named_fault_not_default(core_module, tmp_path, bad_content):
    config = tmp_path / "live_config.json"
    if bad_content is not None:
        config.write_text(bad_content, encoding="utf-8")
    cm = core_module.ConfigManager(config_path=config)
    # Existing loader currently substitutes {} / OFF. D2 requires a named engine fault instead.
    assert getattr(cm, "fault", None) or getattr(cm, "error", None) or getattr(cm, "status", None), "missing named settings-read fault"
    assert not isinstance(cm.config, dict) or cm.config.get("global_controls") is not None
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
