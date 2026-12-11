"""Offline regression for partial Dash state saves."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import traceback
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
LANE_TMP = Path(tempfile.mkdtemp(prefix="dash_baseline6_"))
CFG_DIR = LANE_TMP / "cfg"
CFG_DIR.mkdir(parents=True, exist_ok=True)
CFG_FILE = CFG_DIR / "baseline6.json"
CFG_FILE.write_text("{}", encoding="utf-8")
os.environ.update({
    "HL_LIVE_CONFIG_FILE": str(CFG_FILE),
    "HL_LIVE_ENV_FILE": str(CFG_DIR / "baseline6-missing.env"),
    "HL_LIVE_AUDIT_DIR": str(LANE_TMP / "baseline6-script-audit"),
    "HL_LIVE_WS_ENABLED": "0",
    "HL_LIVE_AUTO_SEND_ENABLED": "0",
    "HL_LIVE_DISABLE_NETWORK_REFRESH": "1",
    "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet",
})

# The save function is pure file/state logic; the offline test does not need the ASGI server.
try:
    import fastapi  # noqa: F401
except ImportError:
    fastapi_stub = types.ModuleType("fastapi")
    responses_stub = types.ModuleType("fastapi.responses")

    class _Response:
        def __init__(self, *args, **kwargs):
            pass

    class _FastAPI:
        def __init__(self, *args, **kwargs):
            pass

        def __getattr__(self, _name):
            return lambda *args, **kwargs: lambda fn: fn

    fastapi_stub.FastAPI = _FastAPI
    fastapi_stub.Request = type("Request", (), {})
    responses_stub.HTMLResponse = _Response
    responses_stub.JSONResponse = _Response
    responses_stub.RedirectResponse = _Response
    sys.modules["fastapi"] = fastapi_stub
    sys.modules["fastapi.responses"] = responses_stub

import HL_Copy_App_SSOT as dash  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def test_dirty_partial_save_preserves_untouched_state() -> None:
    state_file = Path(tempfile.mkdtemp(prefix="baseline6_dirty_", dir=LANE_TMP)) / "ui_state.json"
    old_state_file = dash.UI_STATE_FILE
    dash.UI_STATE_FILE = state_file
    state_file.write_text(json.dumps({
        "norm_base": 40,
        "ranking": {"column": "pnl", "direction": "desc"},
    }), encoding="utf-8")
    try:
        saved = dash.save_ui_state({"ranking": {"direction": "asc"}})
        assert saved["ranking"] == {"column": "pnl", "direction": "asc"}, \
            f"dirty save dropped untouched ranking column: {saved['ranking']}"
        assert saved["norm_base"] == 40, f"dirty save dropped unrelated state: {saved}"
    finally:
        dash.UI_STATE_FILE = old_state_file


def main() -> None:
    try:
        test_dirty_partial_save_preserves_untouched_state()
        RESULTS.append(("DIRTY_SAVE_PRESERVES_STATE", True, ""))
        print("RESULT::DIRTY_SAVE_PRESERVES_STATE_PASS")
    except Exception as exc:
        RESULTS.append(("DIRTY_SAVE_PRESERVES_STATE", False, f"{type(exc).__name__}: {exc}"))
        print(f"RESULT::DIRTY_SAVE_PRESERVES_STATE_FAIL | {type(exc).__name__}: {exc}")
        traceback.print_exc()
    failed = [name for name, ok, _detail in RESULTS if not ok]
    print(f"TOTAL={len(RESULTS)} PASSED={len(RESULTS) - len(failed)} FAILED={len(failed)}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
