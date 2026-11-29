from HL_Copy_App_SSOT import _GLOBAL_CONTROLS_DEFAULTS, _normalise_global_controls


def test_known_unavailable_testnet_market_is_in_default_symbol_blocklist():
    blocked = _normalise_global_controls({})["symbol_blocklist"]
    assert "XYZ:MRVL" in blocked
    assert "XYZ:MRVL" in _GLOBAL_CONTROLS_DEFAULTS["symbol_blocklist"]
