from copy import deepcopy

import pytest

import HL_Copy_App_SSOT as ui
import HL_Live_Copy_Service_Core as engine


def _cases():
    cases = []
    autos = (None, True, False, "true")
    shapes = (
        ("missing global_controls", {}),
        ("global_controls without send_mode", {"global_controls": {}}),
        ("blank send_mode", {"global_controls": {"send_mode": ""}}),
        ("null send_mode", {"global_controls": {"send_mode": None}}),
        ("whitespace send_mode", {"global_controls": {"send_mode": "   "}}),
        ("invalid send_mode", {"global_controls": {"send_mode": "BANANA"}}),
    )
    for shape, base in shapes:
        for auto in autos:
            config = deepcopy(base)
            if auto is not None:
                config["auto_send_enabled"] = auto
            cases.append((f"{shape}; auto_send_enabled={auto!r}", config, "OFF", "UNKNOWN"))
    for raw, engine_expected, ui_expected in (
        ("OFF", "OFF", "OFF"),
        ("ON", "ON", "ON"),
        ("CLOSE", "CLOSE", "CLOSE"),
        ("CLOSE ONLY", "CLOSE", "CLOSE"),
        ("close-only", "OFF", "UNKNOWN"),
        ("close_only", "OFF", "UNKNOWN"),
        ("close only", "OFF", "UNKNOWN"),
        ("on", "OFF", "UNKNOWN"),
        ("clo", "OFF", "UNKNOWN"),
    ):
        cases.append((f"send_mode {raw!r}", {"global_controls": {"send_mode": raw}}, engine_expected, ui_expected))
    return cases


CASES = _cases()


@pytest.mark.parametrize("name,config,engine_expected,ui_expected", CASES, ids=[case[0] for case in CASES])
def test_engine_and_ui_send_mode_resolvers_handle_invalid_values_safely(name, config, engine_expected, ui_expected):
    engine_mode = engine.ConfigManager._send_mode_of(config)
    ui_mode = ui._send_mode(config)

    assert engine_mode == engine_expected, f"{name}: engine resolved {engine_mode!r}"
    assert ui_mode == ui_expected, f"{name}: UI resolved {ui_mode!r}"


def main():
    failures = []
    results = []
    for name, config, engine_expected, ui_expected in CASES:
        engine_mode = engine.ConfigManager._send_mode_of(config)
        ui_mode = ui._send_mode(config)
        ok = engine_mode == engine_expected and ui_mode == ui_expected
        results.append((name, ok))
        if not ok:
            failures.append(
                f"{name}: expected engine={engine_expected!r}, UI={ui_expected!r}; engine={engine_mode!r}, UI={ui_mode!r}"
            )
    for name, ok in results:
        print(f"{'PASS' if ok else 'FAIL'} {name}")
    for failure in failures:
        print(f"FAIL {failure}")
    print(f"TOTAL={len(CASES)} FAILED={len(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
