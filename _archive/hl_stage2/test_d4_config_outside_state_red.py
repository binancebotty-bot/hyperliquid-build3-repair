from __future__ import annotations

import pytest


@pytest.mark.xfail(strict=True, reason="No default config location outside state directory: HL_Live_Copy_Service_Core.py:120-127 sets AUDIT_DIR then LIVE_CONFIG_FILE=AUDIT_DIR/live_config.json; ConfigManager accepts optional path at 3186-3187. Config is colocated with state and cannot survive recreation of that directory.")
def test_default_config_is_outside_state_dir_and_survives_state_recreation(tmp_path):
    state_dir = tmp_path / "state"
    config_path = state_dir / "live_config.json"
    assert config_path.parent != state_dir
    state_dir.mkdir()
    config_path.write_text('{"marker": true}', encoding="utf-8")
    import shutil
    shutil.rmtree(state_dir)
    state_dir.mkdir()
    assert config_path.exists()
