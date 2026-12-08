"""Plain-script suites end with sys.exit() and run their checks at import. Pytest imports every test_*.py to collect it,
and an exit at import aborts the whole folder run. These suites are therefore not collected here; test_script_suites.py runs
each one as a subprocess and checks its exit code. Script mode (python -u file.py) is unchanged."""
import sys

import pytest


@pytest.fixture(autouse=True)
def reset_build3_test_state():
    """Clear persisted state shared by tests before each test function."""
    core = sys.modules.get("HL_Live_Copy_Service_Core")
    if core is None:
        yield
        return

    for name in (
        "OWED_CLOSES_FILE",
        "STANDING_CLOSES_FILE",
        "RECONCILIATION_CSV",
        "MANUAL_LIVE_POSITIONS_FILE",
    ):
        path = getattr(core, name, None)
        if path is not None and path.exists():
            path.unlink()

    # Drop process-level indexes that may otherwise retain rows from deleted files.
    for name in ("_DURABLE_FILL_CACHE", "_SEND_ROWS_CACHE"):
        cache = getattr(core, name, None)
        if isinstance(cache, dict):
            cache.clear()
            if name == "_SEND_ROWS_CACHE":
                cache.update(
                    path=None, ino=None, size=0, mtime=None, tail=b"",
                    rows=None, fields=None, by_oid=None, recovery=None,
                )
    for name, initial in (
        ("_FOLLOWER_DEX_NAMES", {"ms": 0, "names": None}),
        ("_COIN_KEY_CACHE", (None, {})),
        ("_DAY_NOTIONAL_CACHE", {"ms": 0, "vals": {}}),
        ("_CLOID_SUPPORT_CACHE", {}),
    ):
        if hasattr(core, name):
            current = getattr(core, name)
            if isinstance(current, dict):
                current.clear()
                current.update(initial)
            else:
                setattr(core, name, initial)
    yield


collect_ignore = [
    "test_core_timed_close_retry.py",
    "test_core_builder_list_fail_closed.py",
    "test_late_closed_persist.py",
    "test_core_audit_header_cache.py",
    "test_core_cap_size_down.py",
    "test_core_catchup_collapse.py",
    "test_core_csv_field_limit.py",
    "test_core_dust_rules.py",
    "test_core_exposure_fail_cache.py",
    "test_core_follower_dex_exists.py",
    "test_core_gates_alert_only.py",
    "test_core_headroom.py",
    "test_core_headroom_foreign_ws.py",
    "test_core_held_past_limit.py",
    "test_core_intent_outside_lock.py",
    "test_core_liq_isolated.py",
    "test_core_liq_projection.py",
    "test_core_local_first.py",
    "test_core_memory_bounds.py",
    "test_core_no_headroom_dependency.py",
    "test_core_stuck_guard_alarm.py",
    "test_core_send_lock_isolation.py",
    "test_core_send_stage_stamps2.py",
    "test_core_stage_stamps.py",
    "test_core_state_bound_dedupe.py",
    "test_core_tail_read_off_lock.py",
    "test_core_trace_rotation.py",
    "test_core_warm_dex_clients.py",
    "test_core_ws_resubscribe.py",
    "test_csv_field_limit.py",
    "test_http_keepalive.py",
    "test_j2_local_rejects.py",
    "test_j4_pc_run_specs.py",
    "test_run_report_paging.py",
    "test_ui_audit_summary_size.py",
    "test_ui_incremental_edges.py",
    "test_ui_send_attempts_dedupe.py",
]
