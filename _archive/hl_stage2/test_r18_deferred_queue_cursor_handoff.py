"""R18 deferred-to-queue cursor handoff witness. Offline; never start an engine.

Run in a fresh, independently network/filesystem-confined process:
    python -u _archive/hl_stage2/test_lane10_deferred_cursor_handoff.py
Exit 0: all controls and safety invariants pass.
Exit 1: controlled handoff completed but cursor/restart invariant failed.
Exit 2: fixture/setup/barrier/control blocked; not evidence of production RED.
"""
from __future__ import annotations

import os
import queue
import sys
import tempfile
import threading
import traceback
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

W = "0x" + "a" * 40
T = 1_800_000_000_000
TIMEOUT = 10
ROWS = [
    dict(tid=i, time=T + i - 2001, coin="BTC", side="B", dir="Open Long",
         px="100000", sz=".002", startPosition="1")
    for i in (2001, 2002)
]
IDS = {f"hl-execution:{W}:{r['tid']}" for r in ROWS}


class FixtureBlocked(Exception):
    pass


def require(condition, detail):
    if not condition:
        raise FixtureBlocked(detail)


def identity(fill):
    return (fill.leader_fill_id, fill.leader_wallet, fill.coin,
            fill.timestamp_ms, fill.size, fill.side)


EXPECTED = {(f"hl-execution:{W}:{r['tid']}", W, "BTC", r["time"], .002, "BUY")
            for r in ROWS}


class Boundary:
    """Pause the reader after its queue sample and only when it owns no lock.

    Sequential baseline pauses between samples. Either nested order pauses
    after the outer release. Other threads never trigger the barrier.
    """
    def __init__(self, ready, done):
        self.ready = ready
        self.done = done
        self.reader = threading.get_ident()
        self.owned = set()
        self.trace = []
        self.fired = False
        self.waited = False

    def acquired(self, name):
        if threading.get_ident() == self.reader:
            self.owned.add(name)
            self.trace.append(("acquire", name))

    def released(self, name):
        if threading.get_ident() != self.reader:
            return
        self.owned.remove(name)
        self.trace.append(("release", name))
        if self.fired or self.owned or ("release", "queue") not in self.trace:
            return
        self.fired = True
        self.ready.set()
        self.waited = True
        require(self.done.wait(TIMEOUT), "handoff barrier timed out")


class BoundaryLock:
    def __init__(self, boundary, name):
        self.lock = threading.Lock()
        self.boundary = boundary
        self.name = name

    def acquire(self, *args, **kwargs):
        acquired = self.lock.acquire(*args, **kwargs)
        if acquired:
            self.boundary.acquired(self.name)
        return acquired

    def release(self):
        self.lock.release()
        self.boundary.released(self.name)

    def locked(self):
        return self.lock.locked()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *_exc):
        self.release()


class InclusiveREST:
    def __init__(self):
        self.calls = []

    def post(self, url, *, json, timeout):
        self.calls.append(dict(json))
        require(json == {"type": "userFillsByTime", "user": W,
                         "startTime": json["startTime"], "endTime": json["endTime"],
                         "aggregateByTime": False}, "unexpected REST request")
        rows = [dict(row) for row in ROWS
                if json["startTime"] <= row["time"] <= json["endTime"]]
        return SimpleNamespace(json=lambda: rows)


def run_case(c, root, case):
    root.mkdir()
    state_path = root / "runtime.json"
    ledger_path = root / "ledger.json"
    dedupe_dir = root / "dedupe"
    dedupe_dir.mkdir()
    overlap = c.LEADER_POLL_OVERLAP_MS
    require(0 <= overlap < T // 4, "invalid overlap for witness")
    before = T - overlap - 1000
    proposed = T + overlap + 1000
    end = proposed + 1000
    c.atomic_write_json(state_path, {"last_leader_poll_cursor_ms": {W: before},
                                    "live_start_ms": 1})
    # Bind actual methods to only the fields they use. No Core constructor,
    # sender, scheduler loop, worker, SDK client, or exchange account.
    h = object.__new__(c.LiveCopyCore)
    h.ledger = c.ManualLedger(path=ledger_path)
    h.dedupe = c.DedupeStore(c.load_json(state_path, {}), state_dir=dedupe_dir)
    h.dedupe.set_enable_times({W: 1})
    h._idem_lock = threading.Lock()
    h._idem_accepted = set()
    h._queued_lock = threading.Lock()
    h._deferred_lock = threading.Lock()
    h._deferred = {}
    h._deferred_gen = {}
    h._queued_keys = set()
    h._pending_ts = {}
    h._pending_seen = {}
    h._coin_lane = {}
    h._hot_queues = [queue.Queue(maxsize=1 if case == "full" else 4)]
    h._prio_queues = []
    h._held_read_cursor = {}
    fills = [c.LeaderFillIngestor.parse_fill(W, dict(r), "POLL", native_transport=True)
             for r in ROWS]
    require(all(f is not None and not f.native_identity_missing for f in fills),
            "native parse failed")
    require({identity(f) for f in fills} == EXPECTED, "wrong parsed identities")
    generations = {}
    with h._deferred_lock:
        for f in fills:
            k = h._guard_key(f)
            generations[k] = h._set_deferred_hold_locked(k, f, 0.0)
    require(set(generations) == IDS and not h._pending_ts and not h._queued_keys,
            "initial held custody invalid")
    require(not h.dedupe.processed and not h._idem_accepted and
            not h.dedupe._pending_leader and not h.dedupe._confirmed_leader,
            "unexpected prior acceptance")

    def verify_destination():
        require(set(h._queued_keys) == IDS and set(h._pending_ts) == IDS,
                "actual queue publication missing exact leaves")
        require(h._pending_ts == {f.leader_fill_id: (W, f.timestamp_ms) for f in fills},
                "queued wallet/timestamps wrong")
        with h._hot_queues[0].mutex:
            queued = list(h._hot_queues[0].queue)
        require(len(queued) == 2 and {identity(f) for f in queued} == EXPECTED,
                "actual queue payload lost or changed leaves")
        require(not h._deferred and not h._deferred_gen,
                "scheduler did not remove exact old generations")

    def transfer():
        h._replay_due_held(now=1.0)
        verify_destination()

    if case == "before":
        cursor = h.leader_cursor_next(W, proposed)
        require(set(h._deferred) == IDS, "initial held floor disappeared")
        transfer()
    elif case == "after":
        transfer()
        cursor = h.leader_cursor_next(W, proposed)
    elif case == "full":
        sentinel = object()
        h._hot_queues[0].put_nowait(sentinel)
        h._replay_due_held(now=1.0)
        require(set(h._deferred) == IDS and h._deferred_gen == generations,
                "queue-full control did not retain exact generations")
        require({identity(f) for f, _ in h._deferred.values()} == EXPECTED,
                "queue-full control lost held payload")
        require(not h._queued_keys and not h._pending_ts and not h._coin_lane,
                "queue-full rollback failed")
        require(h._hot_queues[0].qsize() == 1 and
                h._hot_queues[0].get_nowait() is sentinel, "queue-full control changed queue")
        cursor = h.leader_cursor_next(W, proposed)
    elif case == "race":
        ready, done = threading.Event(), threading.Event()
        errors = []
        boundary = Boundary(ready, done)
        h._queued_lock = BoundaryLock(boundary, "queue")
        h._deferred_lock = BoundaryLock(boundary, "deferred")

        def scheduler():
            try:
                require(ready.wait(TIMEOUT), "reader never reached queue snapshot boundary")
                transfer()
            except BaseException:
                errors.append(traceback.format_exc())
            finally:
                done.set()

        thread = threading.Thread(target=scheduler, daemon=True)
        thread.start()
        try:
            cursor = h.leader_cursor_next(W, proposed)
        finally:
            thread.join(TIMEOUT)
        require(not thread.is_alive(), "scheduler failed to finish")
        require(boundary.fired and done.is_set() and not errors,
                f"barrier/transfer setup blocked: {errors}")
        verify_destination()
        require(not boundary.owned, "reader still holds lock after handoff")
        print("BARRIER", {"queue_release": boundary.fired,
                          "waited_for_handoff": boundary.waited,
                          "scheduler_completed": done.is_set(),
                          "reader_lock_trace": boundary.trace}, flush=True)
    else:
        raise FixtureBlocked("unknown case")

    # The actual final clamp and persist functions, called in the same order
    # as run_cycle. This fixture isolates that seam, not a full cycle.
    c.persist_leader_poll_cursors(state_path, {W: cursor}, [W], "POLL_OK", end)
    saved_state = c.load_json(state_path, {})
    saved = c.read_leader_poll_cursors(saved_state).get(W)
    require(saved == cursor, "actual cursor persistence failed")
    require(not h.dedupe.processed and not h._idem_accepted and
            not h.dedupe._pending_leader and not h.dedupe._confirmed_leader,
            "unexpected economic acceptance before crash")
    require(not c.read_csv_rows(c.ORDER_INTENTS_CSV) and
            not c.read_csv_rows(c.RECONCILIATION_CSV) and
            not c.read_csv_rows(c.SEND_ATTEMPTS_CSV) and
            not c.read_csv_rows(c.LIVE_FILLS_CSV),
            "unexpected durable disposition in no-worker witness")
    require(not c.HELD_ENTRIES_FILE.exists(), "unexpected durable held-entry file")
    require(h.dedupe.flush_jsonl(), "dedupe flush failed")
    require(not (dedupe_dir / "legacy_leader_execution_quarantine").exists(),
            "unexpected durable legacy quarantine")

    # Abrupt-loss model: do not drain the queue or copy RAM state into the
    # recovery objects. Only the saved cursor, durable dedupe, ledger and
    # independent fake exchange rows survive. Not an actual process kill.
    del h
    recovered = c.DedupeStore(c.load_json(state_path, {}), state_dir=dedupe_dir)
    require(not recovered.dedupe_load_failed and not (recovered.processed & IDS),
            "unexpected durable processed IDs on restart")
    reopened_ledger = c.ManualLedger(path=ledger_path)
    require(reopened_ledger.wallet_coin_position(W, "BTC") == 0.0,
            "unexpected durable follower sleeve")
    start = c.leader_poll_start_ms(saved, end, overlap, end)
    rest = InclusiveREST()
    with patch.object(c, "requests", rest):
        replay, status = c.LeaderFillIngestor().poll_hyperliquid_fills(W, start, end)
    require(status == "POLL_OK" and len(rest.calls) == 1 and
            rest.calls[0]["startTime"] == start, "fake REST replay seam blocked")
    replayed = {identity(f) for f in replay}
    safe = saved <= T and start <= T and replayed == EXPECTED and len(replay) == 2
    print("CASE", case, {"initial_generations": generations, "proposed": proposed,
                         "saved": saved, "effective_start": start,
                         "replayed": sorted(replayed), "missing": sorted(EXPECTED - replayed),
                         "safe": safe}, flush=True)
    return safe


def main():
    # External confinement remains mandatory; these tripwires are not an OS sandbox.
    with tempfile.TemporaryDirectory(prefix="lane10-handoff-") as d:
        root = Path(d)
        os.environ.update(HL_LIVE_AUDIT_DIR=d, HL_LIVE_CONFIG_FILE=str(root / "cfg.json"),
                          HL_LIVE_SOURCE_FILLS=str(root / "missing.csv"),
                          HL_LIVE_ENV_FILE=str(root / "missing.env"),
                          HL_LIVE_AUTO_SEND_ENABLED="0", HL_LIVE_WS_ENABLED="0",
                          HL_LIVE_EARLY_PREWARM="0", HL_LIVE_PREWARM_SYMBOL_META="0",
                          HL_LIVE_PREWARM_SDK_CLIENT="0", HL_LIVE_SCOPE_SWEEP_THREAD="0",
                          HL_LIVE_DISABLE_NETWORK_REFRESH="1")
        class DeniedSDK:
            def __init__(self, *args, **kwargs):
                raise FixtureBlocked("SDK construction forbidden")

            @staticmethod
            def from_key(*args, **kwargs):
                raise FixtureBlocked("SDK account forbidden")

        account = ModuleType("eth_account")
        account.Account = DeniedSDK
        package = ModuleType("hyperliquid")
        package.__path__ = []
        exchange = ModuleType("hyperliquid.exchange")
        exchange.Exchange = DeniedSDK
        import requests
        with patch.dict(sys.modules, {"eth_account": account, "hyperliquid": package,
                                      "hyperliquid.exchange": exchange}), \
             patch.object(requests.sessions.Session, "send",
                          side_effect=FixtureBlocked("HTTP forbidden")) as http:
            import HL_Live_Copy_Service_Core as c
            require(c.AUDIT_DIR.resolve() == root, "audit path escaped temp")
            require(not c.USER_WALLET, "clean environment required")
            require(c.HLAccount is DeniedSDK and c.HLExchange is DeniedSDK,
                    "fake SDK binding failed")
            with patch.object(c.SenderGateway, "_send_real",
                              side_effect=FixtureBlocked("real send forbidden")) as send:
                for case in ("before", "after", "full"):
                    require(run_case(c, root / case, case), f"{case} control failed")
                safe = run_case(c, root / "race", "race")
                require(not send.call_count and not http.call_count,
                        "unexpected send or HTTP attempt")
                print("ZERO_REAL_SENDS", send.call_count, flush=True)
                print("RESULT", "PASS" if safe else "RED", flush=True)
                return 0 if safe else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        traceback.print_exc()
        print("RESULT BLOCKED", flush=True)
        raise SystemExit(2)
