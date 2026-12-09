"""Cold-start, ordering and shutdown regression tests; no engine import or exchange I/O.

Load the actual status classes and run_cycle from the selected Core source. Only
its first cycle phase executes; the fake sender holds it before exchange work.
HL_TEST_CORE_DIR selects the base or candidate checkout for red/green runs.
"""
import ast
import atexit
from dataclasses import dataclass, field, replace
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest


@pytest.fixture
def core():
    path = Path(os.environ.get("HL_TEST_CORE_DIR", Path(__file__).parent)) / "HL_Live_Copy_Service_Core.py"
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    classes = {"_LatestStatusWriteWorker", "CycleSummary", "ServiceStateWriter"}
    functions = {"stop_all_heartbeats", "_drain_status_write_workers"}
    nodes = [n for n in tree.body if (isinstance(n, ast.ClassDef) and n.name in classes)
             or (isinstance(n, ast.FunctionDef) and n.name in functions)]
    live = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "LiveCopyCore")
    nodes.append(next(n for n in live.body if isinstance(n, ast.FunctionDef) and n.name == "run_cycle"))
    ns = dict(globals())
    ns.update(_STATUS_WRITE_WORKERS=[], _STATUS_WRITE_WORKERS_LOCK=threading.Lock(),
              _STATUS_WRITE_SHUTDOWN_LOCK=threading.Lock(), _STATUS_WRITE_SHUTDOWN_TIMEOUT_SEC=1.0,
              _HEARTBEATS=[], _CYCLE_MS_RECENT=[], _CYCLE_STARTED_MONO=None,
              _CYCLE_LAST_COMPLETED_MS=0, DedupeStore=object, fnum=lambda x, default=0: float(x or default),
              _LIVE_INTEGRITY_WRITER=SimpleNamespace(submit=lambda *a: None, report_failure=lambda *a: None),
              write_live_integrity_status=lambda *a: None,
              CORE_RUNTIME_STATE_FILE=None, load_json=lambda *a: {}, copy_cursor_ms=lambda: 0,
              utc_now_ms=lambda: 1, log_error=lambda *a: None)
    # Future annotations match the actual module and keep unrelated types inert.
    future = ast.parse("from __future__ import annotations").body[0]
    exec(compile(ast.Module(body=[future, *nodes], type_ignores=[]), str(path), "exec"), ns)
    try:
        yield ns
    finally:
        ns["_drain_status_write_workers"]()


def test_f1_first_cycle_publishes_before_completion(core):
    entered, release, published = (threading.Event() for _ in range(3))
    observed = []
    writer = core["ServiceStateWriter"]()
    # run_cycle calls this through the class, not the instance.
    core["ServiceStateWriter"].active_exit_guard_state = staticmethod(lambda *a: {})

    class EndProbe(BaseException):
        pass

    def stall():
        entered.set()
        if not release.wait(8):
            raise EndProbe("probe timed out")
        raise EndProbe()

    cfg = SimpleNamespace(stream_wallets=lambda: [], wallet_mode_counts=lambda: {},
                          master_real_orders_enabled=False, send_block_reason="")
    core["ConfigManager"] = lambda: cfg
    fake = SimpleNamespace(cfg=cfg, sender=SimpleNamespace(_owed_stuck_check=stall),
                           intent_builder=SimpleNamespace(), state_writer=writer,
                           dedupe=None, hot_send_workers=1)

    def record(summary, dedupe, cfg):
        if core["_CYCLE_STARTED_MONO"] is not None:
            observed.append(summary)
            published.set()

    writer._write_now = record

    def cycle():
        try:
            core["run_cycle"](fake)
        except EndProbe:
            pass

    worker = threading.Thread(target=cycle, daemon=True)
    writer.start_heartbeat(0.1)
    try:
        worker.start()
        assert entered.wait(3), "cycle never reached the slow phase"
        assert published.wait(3), "cold first cycle had no heartbeat snapshot"
        assert worker.is_alive() and not release.is_set()
        assert observed[0].hot_send_workers == 1
    finally:
        release.set()
        worker.join(3)
        writer.stop_heartbeat()
    assert not worker.is_alive()
    assert observed[0] is not writer._hb_last[0], "heartbeat aliased mutable first-cycle summary"


def test_f2_heartbeat_cannot_replace_newer_cycle_submission(core):
    writer = core["ServiceStateWriter"]()
    old, new = core["CycleSummary"](), core["CycleSummary"](leader_fills_seen=1)
    entered, release, new_done, beat_done, new_at_gate = (threading.Event() for _ in range(5))
    submissions = []

    class ObservedLock:
        def __init__(self):
            self.lock = threading.Lock()

        def __enter__(self):
            if threading.current_thread().name == "cycle-publisher" and self.lock.locked():
                new_at_gate.set()  # the new publisher reached the held serialization lock
            self.lock.acquire()

        def __exit__(self, *args):
            self.lock.release()

    writer._hb_lock = ObservedLock()

    def submit(fn, summary, *args):
        if threading.current_thread().name == "live-status-heartbeat" and not entered.is_set():
            entered.set()
            assert release.wait(5), "test failed to release paused submission"
        submissions.append(summary)
        if summary is new:
            new_at_gate.set()  # without serialization, the newer snapshot was already queued
        if threading.current_thread().name == "live-status-heartbeat":
            beat_done.set()

    writer._worker.submit = submit
    writer.write(old, None)
    writer.start_heartbeat(0.1)
    def publish_new():
        writer.write(new, None)
        new_done.set()
    cycle = threading.Thread(target=publish_new, name="cycle-publisher", daemon=True)
    try:
        assert entered.wait(3), "heartbeat did not reach submit"
        cycle.start()
        assert new_at_gate.wait(3), "new cycle never reached submit or its serialization lock"
    finally:
        release.set()
        if cycle.ident is not None:
            cycle.join(3)
        writer.stop_heartbeat()
    assert beat_done.wait(3), "paused heartbeat never submitted"
    assert new_done.is_set()
    first_new = next(i for i, value in enumerate(submissions) if value is new)
    assert all(value is not old for value in submissions[first_new + 1:]), "older heartbeat submitted after new cycle"


def test_f3_shutdown_joins_heartbeat_before_drain(core):
    writer = core["ServiceStateWriter"]()
    entered, release, stopped, stop_requested = (threading.Event() for _ in range(4))
    submissions = []
    class PausedWait(threading.Event):
        def set(self):
            super().set()
            stop_requested.set()

        def wait(self, timeout=None):
            # Model a tick already released by wait(), but descheduled before submission.
            if self.is_set():
                return True
            entered.set()
            if not release.wait(5):
                return True
            return False
    writer._hb_stop = PausedWait()
    writer._hb_last = (core["CycleSummary"](), None, None)
    writer._worker.submit = lambda *args: submissions.append(args)
    core["_LIVE_INTEGRITY_WRITER"].submit = lambda *args: submissions.append(args)
    writer.start_heartbeat(0.1)
    def shutdown():
        core["_drain_status_write_workers"]()
        stopped.set()
    stopper = threading.Thread(target=shutdown, daemon=True)
    early = False
    try:
        assert entered.wait(3), "heartbeat never reached paused tick"
        stopper.start()
        assert stop_requested.wait(3), "shutdown never set the heartbeat stop event"
        early = stopped.wait(0.3)
    finally:
        release.set()
        if stopper.ident is not None:
            stopper.join(3)
        writer._hb_thread.join(3)
    assert stopped.is_set() and not writer._hb_thread.is_alive()
    assert not early, "status-worker drain returned before heartbeat exited"
    assert not submissions, "stopping heartbeat submitted after stop request"
