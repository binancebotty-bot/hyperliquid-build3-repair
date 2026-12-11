"""Restart-critical wallet invariants exercised without importing the live UI."""

import ast
import json
from typing import Any, Dict, List, Optional
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest


ROOT = Path(__file__).resolve().parents[1]
APP_SOURCE = ROOT / "_archive" / "hl_stage2" / "HL_Copy_App_SSOT.py"


def app_function(name, namespace):
    tree = ast.parse(APP_SOURCE.read_text(encoding="utf-8-sig"))
    node = next(
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(APP_SOURCE), "exec"), namespace)
    return namespace[name]


def wallet_normalizer():
    namespace = {
        "USER_WALLET": "0x" + "a" * 40,
        "Any": Any,
        "Dict": Dict,
        "List": List,
        "Optional": Optional,
    }
    namespace["parse_bool"] = lambda value: str(value).strip().lower() in {"1", "true", "yes", "y", "on"}
    namespace["fnum"] = lambda value, default=0.0: _safe_float(value, default)
    return app_function("normalize_live_wallet_config", namespace), namespace


def _safe_float(value, default):
    try:
        return float(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def test_UI_WALLET_010_wallet_status_and_position_target_representation():
    normalize, namespace = wallet_normalizer()
    namespace["normalize_live_wallet_config"] = normalize
    payload = app_function("_normalise_live_wallet_payload", namespace)(
        {"mode": "LIVE", "copy_mode": "proportional", "norm_base": 7500, "fixed_notional": 25,
         "sender_alias": "leader-b"}
    )
    status = normalize("0x" + "b" * 40, payload)

    assert (status["mode"], status["enabled"], status["service_eligible"]) == ("LIVE", True, True)
    assert (payload["copy_mode"], payload["norm_base"], payload["fixed_notional"]) == ("proportional", 7500, 25)


def test_UI_WALLET_011_wallet_settings_persist_across_restart(tmp_path):
    namespace = {
        "Any": Any, "Dict": Dict, "List": List, "Optional": Optional,
        "LIVE_COPY_CONFIG_FILE": tmp_path / "isolated_live_config.json",
        "LIVE_COPY_AUDIT_DIR": tmp_path / "audit",
        "json": json,
        "time": time,
        "_normalise_global_controls": lambda controls: {},
        "_atomic_write_json": lambda path, payload: path.write_text(json.dumps(payload), encoding="utf-8"),
        "_LIVE_CORE": SimpleNamespace(apply_enable_flip=lambda old, new, now: new),
    }
    load_config = app_function("_load_live_copy_config", namespace)
    save_config = app_function("_save_live_copy_config", namespace)
    original = {
        "wallets": {"0x" + "b" * 40: {"mode": "CLO", "enabled": True, "norm_base": 7500}},
        "archived_wallets": {},
    }

    save_config(original)
    restarted = load_config()

    assert restarted["wallets"] == original["wallets"]
    assert restarted["wallets"]["0x" + "b" * 40]["mode"] == "CLO"


def test_UI_WALLET_012_invalid_wallet_mode_and_copy_mode_are_rejected():
    normalize, namespace = wallet_normalizer()
    namespace["normalize_live_wallet_config"] = normalize
    normalize_payload = app_function("_normalise_live_wallet_payload", namespace)
    normalize_address = app_function("_normalise_wallet_address", namespace)

    with pytest.raises(ValueError, match="BAD_WALLET"):
        normalize_address("0x123")
    with pytest.raises(ValueError, match="BAD_MODE"):
        normalize_payload({"mode": "SEND"})
    with pytest.raises(ValueError, match="BAD_COPY_MODE"):
        normalize_payload({"mode": "LIVE", "copy_mode": "unknown"})
    assert normalize_payload({"mode": "LIVE", "norm_base": "invalid", "fixed_notional": -2})[
        "fixed_notional"
    ] == 0.01


def test_UI_WALLET_013_account_wallet_can_never_be_enabled():
    normalize, _ = wallet_normalizer()
    account_wallet = "0x" + "a" * 40

    status = normalize(account_wallet, {"mode": "LIVE", "enabled": True})

    assert status["mode"] == "OFF"
    assert status["enabled"] is False
    assert status["service_eligible"] is False


def test_UI_WALLET_019_active_wallet_subscription_coverage_is_reported():
    normalize, namespace = wallet_normalizer()
    namespace.update({
        "normalize_live_wallet_config": normalize,
        "_send_mode": lambda config: "OFF",
        "_engine_ws_enabled": lambda health, state: True,
        "_build_health_summary": lambda *args, **kwargs: {},
        "_load_resting_withdraw_pending": lambda: 0,
        "inum": lambda value: int(value or 0),
        "_latest_row": lambda rows, predicate: next((row for row in rows if predicate(row)), {}),
    })
    build_status = app_function("_build_live_top_status", namespace)

    status = build_status(
        {"wallets": {"0x" + "b" * 40: {"mode": "LIVE", "enabled": True, "sender_alias": "leader-b"}}},
        {"ws_summary": {"ws_status": "WS_OK", "wallet_count": 0}, "wallets": {}},
        {}, {}, [], [], [],
    )

    assert status["active_wallets"] == 1
    assert status["ws_restart_needed"] is True
