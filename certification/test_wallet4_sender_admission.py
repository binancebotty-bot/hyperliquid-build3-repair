"""Wallet4: explicit sender aliases and wallet admission are fail closed."""

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP_SOURCE = ROOT / "_archive" / "hl_stage2" / "HL_Copy_App_SSOT.py"


def app_function(name, namespace):
    tree = ast.parse(APP_SOURCE.read_text(encoding="utf-8-sig"))
    node = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(APP_SOURCE), "exec"), namespace)
    return namespace[name]


def test_ui_and_core_use_only_explicit_sender_alias_mapping():
    namespace = {
        "Any": Any, "Dict": Dict, "List": List, "Optional": Optional,
        "normalize_live_wallet_config": lambda *_a, **_k: {"enabled": True},
        "fnum": lambda value, default=0: float(value) if value is not None else default,
        "ENGINE_IGNORED_WALLET_KEYS": (),
    }
    payload = app_function("_normalise_live_wallet_payload", namespace)(
        {"mode": "LIVE", "sender_alias": "desk-a"}
    )
    assert payload["sender_alias"] == "desk-a"

    import sys
    sys.path.insert(0, str(ROOT / "_archive" / "hl_stage2"))
    import HL_Live_Copy_Service_Core as core

    cfg = core.ConfigManager.__new__(core.ConfigManager)
    cfg.config = {"wallets": {"0x" + "b" * 40: {"mode": "LIVE", "enabled": True, "sender_alias": "desk-a"},
                              "0x" + "c" * 40: {"mode": "LIVE", "enabled": True, "name": "desk-b"}}}
    assert cfg.resolve_sender_alias("desk-a") == "0x" + "b" * 40
    assert cfg.resolve_sender_alias("desk-b") is None
    assert cfg.resolve_sender_alias("DESK-A") is None

    validate_aliases = app_function("_enforce_sender_alias_uniqueness", namespace)
    with pytest.raises(ValueError, match="DUPLICATE_SENDER_ALIAS"):
        validate_aliases({"wallets": {"a": {"sender_alias": "desk-a"}, "b": {"sender_alias": "desk-a"}}})

    status_namespace = {
        "Any": Any, "Dict": Dict, "List": List,
        "USER_WALLET": "0x" + "a" * 40,
        "parse_bool": lambda value: str(value).strip().lower() in {"1", "true", "yes", "y", "on"},
        "fnum": lambda value, default=0: float(value) if value is not None else default,
    }
    normalize = app_function("normalize_live_wallet_config", status_namespace)
    missing_alias = normalize("0x" + "b" * 40, {"mode": "LIVE", "enabled": True})
    assert missing_alias["service_eligible"] is False
    assert missing_alias["service_eligibility_reason"] == "SENDER_ALIAS_REQUIRED"


@pytest.mark.parametrize(
    ("wallet_cfg", "expected"),
    [
        ({"mode": "LIVE", "enabled": False, "sender_alias": "desk-a"}, "WALLET_DISABLED"),
        ({"mode": "LIVE", "enabled": True}, "SENDER_ALIAS_UNRESOLVED"),
        ({"mode": "LIVE", "enabled": True, "sender_alias": "desk-a"}, ""),
    ],
)
def test_wallet_admission_requires_enabled_wallet_and_resolved_alias(wallet_cfg, expected):
    import sys
    sys.path.insert(0, str(ROOT / "_archive" / "hl_stage2"))
    import HL_Live_Copy_Service_Core as core

    wallet = "0x" + "b" * 40
    cfg = core.ConfigManager.__new__(core.ConfigManager)
    cfg.config = {"wallets": {wallet: wallet_cfg}}
    assert cfg.wallet_admission(wallet) == expected


def test_unadmitted_fill_is_held_before_dedupe():
    import sys
    sys.path.insert(0, str(ROOT / "_archive" / "hl_stage2"))
    import HL_Live_Copy_Service_Core as core

    wallet = "0x" + "b" * 40
    fill = core.LeaderFill("fill-1", wallet, "BTC", "BUY", 100.0, 1.0, 10, "TEST")
    held = []
    engine = SimpleNamespace(
        cfg=SimpleNamespace(wallet_admission=lambda _wallet: "SENDER_ALIAS_UNRESOLVED"),
        ledger=SimpleNamespace(classify_leader_side_for_wallet=lambda *_args: ("ENTRY", False)),
        _admission_hold_logged=set(),
        _guard_key=lambda _fill: "fill-guard",
        _hold_wallet_admission=lambda _fill, reason: held.append(reason),
        _fill_already_handled=lambda _fill: False,  # stub: a fresh fill in this harness (settle replay-residuals gate)
        _withdraw_and_own_resting_for_leader_fill=lambda _fill: None,  # an entry has no resting leader orders to withdraw here
        # pre_enable is the cursor-only pre-enable silence check, which runs before admission by design. The fill must not
        # reach the dedupe/processing step itself, so the processed set must stay untouched.
        dedupe=SimpleNamespace(pre_enable=lambda *_args: False, processed=set()),
    )
    engine._enable_boundary_disposition = core.LiveCopyCore._enable_boundary_disposition.__get__(engine)
    engine._hold_legacy_identity = lambda item: core.LiveCopyCore._hold_legacy_identity(engine, item)
    sent, status, intent = core.LiveCopyCore._process_leader_fill_inner(engine, fill)
    assert (sent, status, intent) == (False, "WALLET_ADMISSION_HELD", None)
    assert held == ["SENDER_ALIAS_UNRESOLVED"]
    assert "fill-1" not in engine.dedupe.processed
