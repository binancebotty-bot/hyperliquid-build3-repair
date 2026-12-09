"""Red-first tests for the four Codex findings on the heartbeat branch."""
import importlib.util
import os
import re
import sys
import threading
import time

CORE_DIR = os.environ.get("HL_TEST_CORE_DIR", os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CORE_DIR)


def load_core():
    path = os.path.join(CORE_DIR, "HL_Live_Copy_Service_Core.py")
    spec = importlib.util.spec_from_file_location("hl_core_hb2", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["hl_core_hb2"] = mod
    spec.loader.exec_module(mod)
    return mod


core = load_core()


def test_f4_over_budget_is_true_while_a_slow_cycle_is_still_running():
    """A cycle running past the budget is ALREADY over budget; the previous fast cycle must not mask it."""
    core._CYCLE_MS_RECENT[:] = [10]
    core._CYCLE_STARTED_MONO = time.monotonic() - 199.0
    try:
        t = core._cycle_telemetry()
        assert t["cycle_in_progress"] is True
        assert t["cycle_in_progress_ms"] >= 199000, t
        assert t["cycle_over_budget"] is True, f"a 199 s running cycle reported as not over budget: {t}"
    finally:
        core._CYCLE_STARTED_MONO = None


def test_f1_integrity_rebuild_is_not_run_every_beat():
    """The integrity builder scans the append-only files; it must not fire on every 5 s beat."""
    calls = []
    original = core.write_live_integrity_status
    core.write_live_integrity_status = lambda *a, **k: calls.append(time.monotonic())
    os.environ["HL_LIVE_INTEGRITY_MIN_INTERVAL_SEC"] = "0.05"  # isolate cadence from the cycle's own throttle
    writer = core.ServiceStateWriter()
    writer._write_now = lambda *a, **k: None
    writer._hb_last = (object(), object(), None)
    try:
        writer.start_heartbeat(0.2)
        time.sleep(12.0)
    finally:
        writer.stop_heartbeat()
        core.write_live_integrity_status = original
        os.environ.pop("HL_LIVE_INTEGRITY_MIN_INTERVAL_SEC", None)
    assert len(calls) <= 3, f"integrity rebuilt {len(calls)} times in 12 s of 0.2 s beats (expected <=3 with a 30 s clock; base does 11)"


def test_f3_heartbeat_stops_at_shutdown():
    """After shutdown nothing may keep publishing a status for an engine that has stopped."""
    assert hasattr(core, "stop_all_heartbeats"), "no shutdown hook for heartbeats exists"
    writer = core.ServiceStateWriter()
    writer._write_now = lambda *a, **k: None
    writer._hb_last = (object(), object(), None)
    writer.start_heartbeat(0.2)
    time.sleep(0.3)
    thread = writer._hb_thread
    assert thread is not None and thread.is_alive(), "heartbeat never started"
    core.stop_all_heartbeats()
    deadline = time.time() + 2.5
    while time.time() < deadline and thread.is_alive():
        time.sleep(0.05)
    assert not thread.is_alive(), "heartbeat thread survived shutdown"


def test_f2_heartbeat_is_not_gated_to_loop_mode():
    """A long single-shot (--once) run must publish too, not only --loop."""
    src = open(os.path.join(CORE_DIR, "HL_Live_Copy_Service_Core.py"), encoding="utf-8", errors="ignore").read()
    assert "if args.loop:\n            core.state_writer.start_heartbeat" not in src.replace("\r\n", "\n"), \
        "start_heartbeat is still gated to loop mode"
    assert re.search(r"\n        core\.state_writer\.start_heartbeat\(", src.replace("\r\n", "\n")), \
        "start_heartbeat is not called unconditionally on the engine path"


def test_regression_heartbeat_still_publishes_without_a_cycle():
    writer = core.ServiceStateWriter()
    stamps = []
    done = threading.Event()

    def fake_write_now(*a, **k):
        stamps.append(time.monotonic())
        if len(stamps) >= 3:
            done.set()

    writer._write_now = fake_write_now
    writer._hb_last = (object(), object(), None)
    writer.start_heartbeat(0.2)
    try:
        assert done.wait(5.0), f"heartbeat produced only {len(stamps)} writes"
    finally:
        writer.stop_heartbeat()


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
