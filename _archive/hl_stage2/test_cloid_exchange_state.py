import pytest

from HL_Live_Copy_Service_Core import cloid_exchange_state

CLOID = "0x" + "ab" * 16


def fake_fetch(open_orders=None, historical=None, fills=None):
    responses = {
        "openOrders": open_orders or [],
        "historicalOrders": historical or [],
        "userFills": fills or [],
    }

    def fetch(requests):
        return [responses[r["type"]] for r in requests]

    return fetch


def test_filled_when_full_size_fill_exists():
    fetch = fake_fetch(
        historical=[{"coin": "ETH", "cloid": "ab" * 16, "origSz": "2"}],
        fills=[{"coin": "ETH", "cloid": "AB" * 16, "sz": "2"}],
    )
    assert cloid_exchange_state(CLOID, "ETH", fetch) == "FILLED"


def test_partial_when_fill_is_less_than_order_size():
    fetch = fake_fetch(
        historical=[{"coin": "ETH", "cloid": "ab" * 16, "origSz": "2"}],
        fills=[{"coin": "ETH", "cloid": "ab" * 16, "sz": "0.5"}],
    )
    assert cloid_exchange_state(CLOID, "ETH", fetch) == "PARTIAL"


def test_resting_when_open_order_carries_cloid():
    fetch = fake_fetch(open_orders=[{"coin": "ETH", "cloid": "ab" * 16, "origSz": "2", "sz": "2"}])
    assert cloid_exchange_state(CLOID, "ETH", fetch) == "RESTING"


def test_absent_when_all_endpoints_are_clear():
    assert cloid_exchange_state(CLOID, "ETH", fake_fetch()) == "ABSENT"


def test_lookup_failure_raises_instead_of_absent():
    def fail(_requests):
        raise OSError("network unavailable")

    with pytest.raises(LookupError):
        cloid_exchange_state(CLOID, "ETH", fail)


if __name__ == "__main__":
    cases = [
        ("FILLED", test_filled_when_full_size_fill_exists),
        ("PARTIAL", test_partial_when_fill_is_less_than_order_size),
        ("RESTING", test_resting_when_open_order_carries_cloid),
        ("ABSENT", test_absent_when_all_endpoints_are_clear),
        ("LOOKUP_FAILURE", test_lookup_failure_raises_instead_of_absent),
    ]
    failed = 0
    for name, case in cases:
        try:
            case()
            print(f"RESULT::{name}_PASS")
        except Exception as exc:
            failed += 1
            print(f"RESULT::{name}_FAIL {exc!r}")
    print(f"TOTAL={len(cases)} FAILED={failed}")
    raise SystemExit(1 if failed else 0)
