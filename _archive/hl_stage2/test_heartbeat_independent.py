"""Fix 1: the status documents must be published on their own timer.

Behavioural, no network, no real engine. The core module is imported from
HL_TEST_CORE_DIR so the same test can be run against the base commit (RED) and
the fix (GREEN).
"""
import importlib.util
import os
import sys
import threading
import time

CORE_DIR = os.environ.get("HL_TEST_CORE_DIR", os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CORE_DIR)


def load_core():
    path = os.path.join(CORE_DIR, "HL_Live_Copy_Service_Core.py")
    spec = importlib.util.spec_from_file_location("hl_core_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["hl_core_under_test"] = mod  # dataclasses resolve their module through sys.modules
    spec.loader.exec_module(mod)
    return mod


core = load_core()


def test_heartbeat_publishes_without_a_cycle():
    """A heartbeat must refresh the state document while no cycle writes anything.

    This is the regression: the document used to be written only at the end of a
    cycle, so a 200 s cycle left the surface 200 s behind.
    """
    writer = core.ServiceStateWriter()
    assert hasattr(writer, "start_heartbeat"), "start_heartbeat missing: no timer-driven publisher exists"

    stamps = []
    done = threading.Event()

    def fake_write_now(summary, dedupe, cfg):
        stamps.append(time.monotonic())
        if len(stamps) >= 3:
            done.set()

    writer._write_now = fake_write_now
    writer._hb_last = (object(), object(), None)
    writer.start_heartbeat(0.2)
    try:
        assert done.wait(5.0), f"heartbeat produced only {len(stamps)} writes in 5 s at 0.2 s interval"
    finally:
        writer.stop_heartbeat()
    assert len(stamps) >= 3, f"expected >=3 heartbeat writes, got {len(stamps)}"


def test_slow_cycle_is_reported_honestly():
    """A cycle that has been running for 199 s must read as 199 s, not as healthy-and-fast."""
    core._CYCLE_MS_RECENT[:] = [199639]
    core._CYCLE_STARTED_MONO = time.monotonic() - 199.6
    core._CYCLE_LAST_COMPLETED_MS = 1796817771000
    try:
        t = core._cycle_telemetry()
        assert t["cycle_in_progress"] is True, "a running cycle must be reported as in progress"
        assert t["cycle_in_progress_ms"] >= 199000, f"in-progress time understated: {t['cycle_in_progress_ms']}"
        assert t["last_cycle_ms"] == 199639, f"last cycle duration not reported truthfully: {t['last_cycle_ms']}"
        assert t["cycle_over_budget"] is True, "a 199 s cycle must be flagged over budget"
    finally:
        core._CYCLE_STARTED_MONO = None


def test_idle_engine_reports_no_cycle_in_progress():
    core._CYCLE_STARTED_MONO = None
    core._CYCLE_MS_RECENT[:] = [12]
    t = core._cycle_telemetry()
    assert t["cycle_in_progress"] is False
    assert t["cycle_in_progress_ms"] == 0
    assert t["last_cycle_ms"] == 12
    assert t["cycle_over_budget"] is False, "a fast cycle must not be flagged over budget"


def test_payload_carries_cycle_telemetry():
    """The published document must actually contain these fields."""
    src = __import__("inspect").getsource(core.ServiceStateWriter._write_now)
    assert "_cycle_telemetry()" in src, "the status payload does not include the cycle telemetry"


if __name__ == "__main__":
    total = failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            total += 1
            try:
                fn()
                print(f"RESULT::{name}_PASS")
            except Exception as exc:
                failed += 1
                print(f"RESULT::{name}_FAIL {type(exc).__name__}: {exc}")
    print(f"TOTAL={total} FAILED={failed}")
    sys.exit(1 if failed else 0)
