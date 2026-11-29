from HL_Copy_App_SSOT import _GLOBAL_CONTROLS_DEFAULTS, _normalise_global_controls


def test_known_unavailable_testnet_market_is_in_default_symbol_blocklist():
    blocked = _normalise_global_controls({})["symbol_blocklist"]
    assert "XYZ:MRVL" in blocked
    assert "XYZ:MRVL" in _GLOBAL_CONTROLS_DEFAULTS["symbol_blocklist"]
import pytest


@pytest.mark.parametrize("coin", [" XYZ:MRVL ", "XYZ:MRVL\r", "xyz:mrvl"])
def test_blocklist_matches_normalized_tested_symbol(coin):
    import HL_Live_Copy_Service_Core as core

    cfg = object.__new__(core.ConfigManager)
    cfg.config = {"global_controls": {"symbol_blocklist": ["XYZ:MRVL"]}}
    assert cfg.is_symbol_allowed(coin) == (False, "SYMBOL_BLOCKED")


@pytest.mark.parametrize("block_entry", [" XYZ:MRVL ", "XYZ:MRVL\r", "xyz:mrvl"])
def test_blocklist_matches_normalized_configured_entry(block_entry):
    import HL_Live_Copy_Service_Core as core

    cfg = object.__new__(core.ConfigManager)
    cfg.config = {"global_controls": {"symbol_blocklist": [block_entry]}}
    assert cfg.is_symbol_allowed("XYZ:MRVL") == (False, "SYMBOL_BLOCKED")


def test_blocklisted_entry_is_blocked_but_owned_close_is_sent():
    import os
    from unittest.mock import patch
    from test_core_add_hold_pending_close import AddHoldPendingCloseTest, WALLET, make_intent

    import HL_Live_Copy_Service_Core as core

    cfg = object.__new__(core.ConfigManager)
    cfg.config = {"global_controls": {"symbol_blocklist": ["XYZ:MRVL"]},
                  "wallets": {WALLET: {"enabled": True, "mode": "LIVE"}}}
    builder = object.__new__(core.IntentBuilder)
    builder.cfg = cfg
    fill = core.LeaderFill("fill-entry", WALLET, "XYZ:MRVL", "BUY", 100.0, 1.0, core.utc_now_ms(), "TEST")
    for lifecycle in ("ENTRY", "ADD"):
        assert builder._decision(WALLET, fill, lifecycle, 100.0, 1.0) == ("SYMBOL_UNAVAILABLE", "SYMBOL_BLOCKED")

    sender, rows = AddHoldPendingCloseTest().sender()
    close = make_intent(side="BUY", lifecycle="EXIT")
    close.fill = core.replace(close.fill, coin="XYZ:MRVL")
    close.sleeve_id = f"sleeve:{WALLET}:XYZ:MRVL"
    sender.ledger.wallet_coin_position = lambda _w, coin: -10.0 if coin == "XYZ:MRVL" else 0.0
    sender._pre_send_ownership_gate = lambda _intent: (True, {"status": "OWNED_SLEEVE"})
    with patch.dict(os.environ, {"HL_LIVE_MOCK_SEND": "1"}):
        result = sender.send_if_allowed(close)
    assert sender._reduce_only_for_intent(close) is True
    assert result == (True, "MOCK_ORDER_SENT")
    assert any(row[1] == "MOCK_ORDER_SENT" for row in rows)
