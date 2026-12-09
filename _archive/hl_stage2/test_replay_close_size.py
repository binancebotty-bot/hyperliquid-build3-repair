from HL_Live_Copy_Service_Core import replay_close_size

def test_sleeve_limits_size():
    assert replay_close_size(10, 3, 8, 0, 1, 10) == (3, "")
def test_exchange_position_limits_size():
    assert replay_close_size(10, 8, 4, 0, 1, 10) == (4, "")
def test_in_flight_is_subtracted():
    assert replay_close_size(10, 8, 9, 2, 1, 10) == (6, "")
def test_zero_remaining_size():
    assert replay_close_size(2, 8, 9, 2, 1, 10) == (0.0, "NO_APPLICABLE_SIZE")
def test_min_notional_blocks():
    assert replay_close_size(1, 8, 9, 0, 20, 10) == (0.0, "NO_APPLICABLE_SIZE")
def test_side_mismatch_blocks():
    assert replay_close_size(2, 8, -9, 0, 1, 10) == (0.0, "SIDE_MISMATCH")
def test_short_close_is_negative():
    assert replay_close_size(-5, 8, -7, 1, 1, 10) == (-4, "")

if __name__ == "__main__":
    import inspect
    for name, test in sorted(globals().copy().items()):
        if name.startswith("test_"):
            try:
                test()
                print(f"RESULT::{name}_PASS")
            except Exception as exc:
                print(f"RESULT::{name}_FAIL {exc}")
                raise
    print("TOTAL=7 FAILED=0")
