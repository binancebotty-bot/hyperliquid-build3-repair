"""Wallet4 (rewritten 10 Dec for the current rule): a sender alias is an explicit label only. A label never gates,
holds or redirects a wallet, and there is no alias-to-wallet resolution or label-based admission in the engine."""

import ast
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP_SOURCE = ROOT / "_archive" / "hl_stage2" / "HL_Copy_App_SSOT.py"
CORE_SOURCE = ROOT / "_archive" / "hl_stage2" / "HL_Live_Copy_Service_Core.py"


def app_function(name, namespace):
    tree = ast.parse(APP_SOURCE.read_text(encoding="utf-8-sig"))
    node = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(APP_SOURCE), "exec"), namespace)
    return namespace[name]


def _core():
    sys.path.insert(0, str(ROOT / "_archive" / "hl_stage2"))
    import HL_Live_Copy_Service_Core as core
    return core


def test_alias_is_an_explicit_label_kept_in_the_payload():
    namespace = {
        "Any": Any, "Dict": Dict, "List": List, "Optional": Optional,
        "normalize_live_wallet_config": lambda *_a, **_k: {"enabled": True},
        "fnum": lambda value, default=0: float(value) if value is not None else default,
        "ENGINE_IGNORED_WALLET_KEYS": (),
    }
    payload = app_function("_normalise_live_wallet_payload", namespace)({"mode": "LIVE", "sender_alias": "desk-a"})
    assert payload["sender_alias"] == "desk-a"


def test_duplicate_alias_is_still_rejected_at_save():
    namespace = {"Any": Any, "Dict": Dict, "List": List, "Optional": Optional}
    validate_aliases = app_function("_enforce_sender_alias_uniqueness", namespace)
    with pytest.raises(ValueError, match="DUPLICATE_SENDER_ALIAS"):
        validate_aliases({"wallets": {"a": {"sender_alias": "desk-a"}, "b": {"sender_alias": "desk-a"}}})


def test_alias_cannot_redirect_a_wallet():
    core = _core()
    cfg = core.ConfigManager.__new__(core.ConfigManager)
    cfg.config = {"wallets": {"0x" + "b" * 40: {"mode": "LIVE", "enabled": True, "sender_alias": "desk-a"},
                              "0x" + "c" * 40: {"mode": "LIVE", "enabled": True, "name": "desk-b"}}}
    # no alias-to-wallet resolution exists, so a label cannot point a fill at another wallet
    assert not hasattr(cfg, "resolve_sender_alias")


@pytest.mark.parametrize("wallet_cfg", [
    {"mode": "LIVE", "enabled": True},
    {"mode": "LIVE", "enabled": True, "sender_alias": "desk-a"},
    {"mode": "LIVE", "enabled": True, "sender_alias": "unknown-label"},
])
def test_a_label_never_gates_an_enabled_wallet(wallet_cfg):
    core = _core()
    wallet = "0x" + "b" * 40
    cfg = core.ConfigManager.__new__(core.ConfigManager)
    cfg.config = {"wallets": {wallet: wallet_cfg}}
    # no label-based admission exists on the config; the enabled flag is the only wallet gate
    assert not hasattr(cfg, "wallet_admission")
    assert cfg.wallet_enabled(wallet) is True


def test_no_admission_hold_path_remains_in_the_core():
    text = CORE_SOURCE.read_text(encoding="utf-8-sig")
    assert "WALLET_ADMISSION_HELD" not in text
    assert "SENDER_ALIAS_UNRESOLVED" not in text
    assert "_hold_wallet_admission" not in text
