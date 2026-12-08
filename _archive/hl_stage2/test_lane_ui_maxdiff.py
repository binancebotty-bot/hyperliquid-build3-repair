#!/usr/bin/env python3
"""Verify UI max close adverse diff changes the engine's next-cycle threshold.

Run: HL_ENABLE_LIVE_SEND=0 python test_lane_ui_maxdiff.py
"""
from __future__ import annotations

import importlib
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import HL_Live_Copy_Service_Core as core


def _load_ui_without_env_file():
    original_exists = Path.exists

    def safe_exists(path: Path) -> bool:
        if path.name == "hl_stage2.env":
            return False
        return original_exists(path)

    with patch.object(Path, "exists", safe_exists):
        return importlib.import_module("HL_Copy_App_SSOT")


def test_lane_ui_maxdiff() -> None:
    with tempfile.TemporaryDirectory(prefix="lane_ui_maxdiff_") as tmp:
        path = Path(tmp) / "live_config.json"
        path.write_text(json.dumps({"global_controls": {"max_close_adverse_diff_pct": 0.2}}), encoding="utf-8")
        config = core.ConfigManager(config_path=path)
        assert config.max_close_adverse_diff_pct() == 0.2

        ui = _load_ui_without_env_file()
        ui.LIVE_COPY_CONFIG_FILE = path
        ui.LIVE_COPY_AUDIT_DIR = Path(tmp) / "audit"
        from fastapi.testclient import TestClient

        with TestClient(ui.app) as client:
            saved = client.post("/api/global-controls", json={"max_close_adverse_diff_pct": 0.45})
            assert saved.status_code == 200, saved.text
            shown = client.get("/api/global-controls").json()["global_controls"]
            engine_value = config.max_close_adverse_diff_pct()
            assert engine_value == 0.45
            assert core.close_diff_alert_bps(engine_value) == 45.0
            assert shown["max_close_adverse_diff_pct"] == engine_value
            assert shown["close_diff_alert_bps"] == 45.0


def main() -> int:
    try:
        test_lane_ui_maxdiff()
        print("RESULT::LANE_UI_MAXDIFF_PASS")
        return 0
    except Exception as exc:
        print(f"RESULT::LANE_UI_MAXDIFF_FAIL | {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
