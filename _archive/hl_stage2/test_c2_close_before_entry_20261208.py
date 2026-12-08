"""C2 red test: a queued leader close is sent before a pending entry batch on the same hot worker.

Drives the production path LiveCopyCore._run_plan -> _drain_priority -> _drain_priority_inner
with a real priority queue. Run: python test_c2_close_before_entry_20261208.py
"""
import os
import queue
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("HL_LIVE_HOT_INNER", "1")  # single lane: deterministic order
import HL_Live_Copy_Service_Core as core


def make_worker(sends):
    svc = core.LiveCopyCore.__new__(core.LiveCopyCore)
    svc._hot_stop_event = threading.Event()
    svc._prio_queues = [queue.Queue()]
    svc._hot_queues = [queue.Queue()]
    svc._coin_locks = {}
    svc._coin_locks_guard = threading.Lock()
    svc._entry_sends_blocked_reason = ""
    svc._plan_batch = lambda batch: list(batch)
    svc._release_queued = lambda batch, q: None

    def _process(fill, _unused, _block):
        sends.append((fill.leader_fill_id, fill.coin))

    svc._process_leader_fill = _process
    return svc


def fill(fid, side, size, coin="PNUT"):
    return core.LeaderFill(fid, "leader", coin, side, 1.0, size, 1, "TEST")


class CloseBeforeEntryTest(unittest.TestCase):
    def test_queued_close_is_sent_before_pending_entry_batch(self):
        sends = []
        svc = make_worker(sends)
        entry_batch = [fill("entry-1", "BUY", 2.0), fill("entry-2", "BUY", 3.0)]
        close = fill("close-1", "SELL", 1.0)
        svc._prio_queues[0].put_nowait(close)  # the close arrived while the entry batch was planned
        svc._run_plan(0, entry_batch)
        self.assertEqual(
            [fid for fid, _ in sends],
            ["close-1", "entry-1", "entry-2"],
            "a queued close must be sent before any pending entry",
        )

    def test_close_arriving_mid_batch_goes_before_next_entry(self):
        sends = []
        svc = make_worker(sends)
        close = fill("close-2", "SELL", 1.0)
        entries = [fill("entry-a", "BUY", 1.0), fill("entry-b", "BUY", 1.0)]
        real = svc._process_leader_fill

        def _process(f, u, b):
            real(f, u, b)
            if f.leader_fill_id == "entry-a":
                svc._prio_queues[0].put_nowait(close)  # close lands while entry-a is being sent

        svc._process_leader_fill = _process
        svc._run_plan(0, entries)
        self.assertEqual([fid for fid, _ in sends], ["entry-a", "close-2", "entry-b"])


if __name__ == "__main__":
    unittest.main()
