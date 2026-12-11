"""Lane 8 (Astra P1, ENG-007/ENG-011): replay ownership under concurrency.

Two red-first barrier schedules:

1. Snapshot publication. Writer one takes the restart image snapshot while it contains
   [A], then stalls before it is acknowledged. A newer snapshot [A,B] is persisted and
   acknowledged. When writer one is released the acknowledged image must still contain
   B: publication is serialised by a monotonic snapshot order, so a stale snapshot never
   replaces a newer acknowledged one. A restart reads the image back and must see B.

2. Scheduler ownership. A fill held for unreadable truth is due and is dispatched to a
   worker. The worker re-holds the same fill (still unreadable) before the scheduler's
   dispatch call returns. The scheduler may remove only the hold generation it actually
   dispatched, so the newer re-held generation stays held and the durable poll cursor is
   still held at that fill for a restart.

Run: python -u test_lane8_replay_concurrency_20261211.py
     python -m pytest -q test_lane8_replay_concurrency_20261211.py
No network, no orders.
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="lane8_replay_"))
os.environ.update(
    {
        "HL_LIVE_AUDIT_DIR": str(TMP),
        "HL_LIVE_ENV_FILE": str(TMP / "missing.env"),
        "HL_LEADER_NETWORK": "testnet",
        "HL_FOLLOWER_NETWORK": "testnet",
        "HL_LIVE_WS_ENABLED": "0",
        "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
        "HL_LIVE_PREWARM_SYMBOL_META": "0",
        "HL_LIVE_PREWARM_SDK_CLIENT": "0",
        "HL_LIVE_HL_PRIVATE_KEY": "test-stub-key",
    }
)
sys.path.insert(0, str(HERE))
import _test_isolation  # noqa: F401,E402  (test data and network isolation)
import HL_Live_Copy_Service_Core as c  # noqa: E402

LEADER = "0xa1d4fc32f21d9d77a4c20a6ac4b748815912c07c"
M = c.LiveCopyCore


def make_fill(fid: str, coin: str = "BTC", ts: int = 1) -> "c.LeaderFill":
    return c.LeaderFill(fid, LEADER, coin, "BUY", 100.0, 1.0, ts, "TEST")


def make_intent(intent_id: str, fill: "c.LeaderFill") -> "c.Intent":
    return c.Intent(
        intent_id=intent_id,
        fill=fill,
        copy_side="BUY",
        copy_size=1.0,
        copy_notional=100.0,
        wallet_mode="LIVE",
        copy_mode="fixed",
        decision="ENTRY_ALLOWED",
        reason="ENTRY",
        sleeve_id="leader|BTC",
        position_id="",
        position_direction_before="FLAT",
        wallet_position_before=0.0,
        coin_net_before=0.0,
        reduce_only_intended=False,
        reduce_only_sent_planned=False,
        created_at_ms=c.utc_now_ms(),
        notes="lifecycle=ENTRY",
    )


def held_core(path: Path) -> "c.LiveCopyCore":
    """A core with only the held-entry persistence/loading state wired (no process init)."""
    h = object.__new__(M)
    h._held_path = path
    h._deferred_lock = threading.Lock()
    h._deferred_thread = None
    h._held_entries = {}
    h._start_held_entry_thread = lambda: None
    return h


class SnapshotPublicationBarrier(unittest.TestCase):
    def test_acknowledged_restart_image_does_not_lose_b(self):
        path = TMP / "held_lane8_publish.json"
        h = held_core(path)
        a, b = make_fill("lane8-A"), make_fill("lane8-B")
        h._held_entries["lane8-A"] = (
            a,
            make_intent("lane8-A", a),
            "WALLET_ADMISSION_HELD",
        )

        real_write = c.atomic_write_json
        writer_one_stalled = threading.Event()
        release_writer_one = threading.Event()

        def gated_write(target, payload):
            # Writer one has already taken its [A] snapshot; hold it here, before any
            # publication ordering decision, so the newer [A,B] image can be acknowledged.
            if threading.current_thread().name == "lane8-writer-one":
                writer_one_stalled.set()
                if not release_writer_one.wait(8):
                    raise RuntimeError("lane8 writer one was never released")
            return real_write(target, payload)

        def writer_one() -> None:
            h._persist_held_entries()

        c.atomic_write_json = gated_write
        t1 = threading.Thread(target=writer_one, name="lane8-writer-one", daemon=True)
        try:
            t1.start()
            self.assertTrue(
                writer_one_stalled.wait(5), "writer one never took the [A] snapshot"
            )
            # A second writer persists the newer acknowledged image [A,B].
            with h._deferred_lock:
                h._held_entries["lane8-B"] = (
                    b,
                    make_intent("lane8-B", b),
                    "WALLET_ADMISSION_HELD",
                )
            h._persist_held_entries()
            release_writer_one.set()
            t1.join(8)
            self.assertFalse(t1.is_alive(), "writer one did not finish")
        finally:
            release_writer_one.set()
            c.atomic_write_json = real_write
            t1.join(8)

        # A restart reads the acknowledged restart image back.
        restarted = held_core(path)
        restarted._load_held_entries()
        self.assertIn("lane8-A", restarted._held_entries, "the restart image lost A")
        self.assertIn(
            "lane8-B",
            restarted._held_entries,
            "the acknowledged restart image lost B: a stale snapshot overwrote a newer one",
        )


class SchedulerHoldGenerationBarrier(unittest.TestCase):
    def _core(self):
        core = object.__new__(M)
        core._deferred = {}
        core._deferred_lock = threading.Lock()
        core._deferred_thread = None
        core._queued_lock = threading.Lock()
        core._queued_keys = set()
        core._pending_ts = {}
        return core

    def test_worker_rehold_before_dispatch_returns_is_not_removed(self):
        core = self._core()
        fill = make_fill("lane8-reheld", ts=c.utc_now_ms() - 1_000)
        key = M._guard_key(fill)
        core._deferred[key] = (fill, time.monotonic() - 1.0)  # due now
        if hasattr(core, "_deferred_gen"):
            core._deferred_gen[key] = 0

        reheld = threading.Event()
        allow_return = threading.Event()
        new_due = time.monotonic() + 60.0
        setter = getattr(core, "_set_deferred_hold_locked", None)

        def dispatch(f) -> bool:
            # The dispatched worker finds truth still unreadable and re-holds its fill
            # before the scheduler's dispatch call returns.
            with core._deferred_lock:
                if setter is not None:
                    setter(key, f, new_due)
                else:  # base: no generation-aware re-hold exists, the raw hold is all there is
                    core._deferred[key] = (f, new_due)
            reheld.set()
            if not allow_return.wait(5):
                raise RuntimeError("lane8 dispatch was never released")
            return True

        core._dispatch_fill = dispatch

        def scheduler() -> None:
            M._replay_due_held(core)

        t = threading.Thread(target=scheduler, name="lane8-scheduler", daemon=True)
        try:
            t.start()
            self.assertTrue(
                reheld.wait(5), "the dispatched worker never re-held its fill"
            )
            allow_return.set()
            t.join(8)
            self.assertFalse(t.is_alive(), "the scheduler did not return")
        finally:
            allow_return.set()
            t.join(8)

        self.assertIn(
            key,
            core._deferred,
            "the scheduler removed the newer hold its dispatched worker created",
        )
        self.assertEqual(core._deferred[key][1], new_due)

        # Restart safety: the re-held fill still holds the durable poll cursor, so a
        # restart re-reads it from the leader poll instead of losing it.
        proposed = c.utc_now_ms() + 60_000
        floor = M.leader_cursor_next(core, LEADER, proposed)
        self.assertLessEqual(
            floor,
            int(fill.timestamp_ms),
            "the re-held fill no longer holds the poll cursor for a restart",
        )

    def test_plain_dispatch_still_releases_the_hold(self):
        core = self._core()
        fill = make_fill("lane8-plain", ts=c.utc_now_ms() - 1_000)
        key = M._guard_key(fill)
        core._deferred[key] = (fill, time.monotonic() - 1.0)
        core._dispatch_fill = lambda f: True
        M._replay_due_held(core)
        self.assertNotIn(
            key,
            core._deferred,
            "an ordinary accepted dispatch left the old hold behind",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
