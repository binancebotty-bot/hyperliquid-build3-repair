"""Offline witnesses for the deferred-generation port, not held-entry replay CAS."""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _test_isolation  # noqa: F401
import test_flip_close_gate_20261211 as flip

c = flip.c
M = c.LiveCopyCore


class DeferredGeneration(unittest.TestCase):
    def core_and_fill(self):
        core, fill, _, _ = flip._flip_core("sent")
        core._deferred = {}
        core._deferred_thread = SimpleNamespace(is_alive=lambda: True)
        core._queued_lock = threading.Lock()
        core._queued_keys, core._pending_ts = set(), {}
        core._rows_for_held_siblings = lambda *_: None
        core._past_send_keys = set()
        core._hold_wallet_admission(fill, "test")
        return core, fill, core._guard_key(fill)

    def run_rehold(self, kind):
        core, fill, key = self.core_and_fill()
        old_due = core._deferred[key][1]
        prior = getattr(core, "_deferred_gen", {}).get(key, 0)
        reheld, allow_return = threading.Event(), threading.Event()
        errors = []

        def work():
            try:
                if kind == "admission":
                    core._hold_wallet_admission(fill, "test")
                elif kind == "exception":
                    core._terminal_after_exception(fill, RuntimeError("fake pre-send exception"))
                elif kind == "truth":
                    intent = SimpleNamespace(decision="SEND_BLOCKED_RISK",
                                             reason="UNRECOGNISED_HOLD fixture",
                                             notes="lifecycle=ENTRY",
                                             reduce_only_intended=False)
                    self.assertTrue(M._defer_unreadable_truth(core, fill, intent, []))
            except BaseException as exc:
                errors.append(exc)
            finally:
                reheld.set()

        worker = threading.Thread(target=work, daemon=True)

        def dispatch(got):
            self.assertIs(got, fill)
            worker.start()
            self.assertTrue(reheld.wait(4))
            self.assertTrue(allow_return.wait(4))
            return True

        core._dispatch_fill = dispatch
        scheduler = threading.Thread(target=core._replay_due_held,
                                     args=(old_due + 0.01,), daemon=True)
        try:
            scheduler.start()
            self.assertTrue(reheld.wait(4), "worker did not reach the active dispatch")
            self.assertEqual(errors, [])
            self.assertIn(key, core._deferred)
            allow_return.set()
            scheduler.join(4)
            self.assertFalse(scheduler.is_alive())
            self.assertIn(key, core._deferred, "accepted dispatch removed a newer hold")
            self.assertGreater(core._deferred_gen[key], prior)
            self.assertEqual(M.leader_cursor_next(core, fill.leader_wallet, fill.timestamp_ms + 5000),
                             fill.timestamp_ms)
        finally:
            allow_return.set()
            scheduler.join(4)
            if worker.ident is not None:
                worker.join(4)

    def test_wallet_admission_rehold_retains_cursor_floor(self):
        self.run_rehold("admission")

    def test_pre_send_exception_rehold_retains_cursor_floor(self):
        self.run_rehold("exception")

    def test_unreadable_truth_rehold_retains_cursor_floor(self):
        self.run_rehold("truth")

    def test_refusal_keeps_same_generation_and_cursor_floor(self):
        core, fill, key = self.core_and_fill()
        saved = core._deferred[key]
        before = getattr(core, "_deferred_gen", {}).copy()
        core._dispatch_fill = lambda _: False
        core._replay_due_held(saved[1] + 0.01)
        self.assertEqual(core._deferred[key], saved)
        self.assertEqual(getattr(core, "_deferred_gen", {}), before)
        self.assertEqual(M.leader_cursor_next(core, fill.leader_wallet, fill.timestamp_ms + 5000),
                         fill.timestamp_ms)

    def test_accepted_offer_removes_unchanged_generation_and_pending_sets_floor(self):
        core, fill, key = self.core_and_fill()

        def dispatch(f):
            with core._queued_lock:
                core._pending_ts[key] = (f.leader_wallet.lower(), f.timestamp_ms)
            return True

        core._dispatch_fill = dispatch
        core._replay_due_held(core._deferred[key][1] + 0.01)
        self.assertNotIn(key, core._deferred)
        self.assertNotIn(key, getattr(core, "_deferred_gen", {}))
        self.assertEqual(M.leader_cursor_next(core, fill.leader_wallet, fill.timestamp_ms + 5000),
                         fill.timestamp_ms)


class HeldStoreSerialization(unittest.TestCase):
    def test_mixed_writers_keep_snapshot_and_write_serialized(self):
        for strict_first in (True, False):
            with self.subTest(strict_first=strict_first), tempfile.TemporaryDirectory() as tmp:
                core, fill, _, _ = flip._flip_core("sent")
                core._held_path = Path(tmp) / "held.json"
                opening = core.intent_builder.build_all(fill)[-1]
                core._held_entries = {"A": (fill, opening, "A")}
                entered, release = threading.Event(), threading.Event()
                write = c.atomic_write_json
                snapshots, strict_results = [], []
                writer_errors = []

                def gated(path, payload):
                    snapshots.append([row["reason"] for row in payload])
                    if threading.current_thread().name == "lane8-first":
                        entered.set()
                        if not release.wait(4):
                            raise RuntimeError("first write was not released")
                    return write(path, payload)

                def persist(strict, add=False):
                    try:
                        if add:
                            with core._deferred_lock:
                                other = c.replace(opening, intent_id="second")
                                core._held_entries["B"] = (fill, other, "B")
                        if strict:
                            strict_results.append(core._persist_held_entries_strict())
                        else:
                            core._persist_held_entries()
                    except BaseException as exc:
                        writer_errors.append(exc)

                one = threading.Thread(target=persist, args=(strict_first,), name="lane8-first", daemon=True)
                two = threading.Thread(target=persist, args=(not strict_first, True), daemon=True)
                with patch.object(c, "atomic_write_json", gated):
                    try:
                        one.start()
                        self.assertTrue(entered.wait(4))
                        acquired = core._deferred_lock.acquire(blocking=False)
                        if acquired:
                            core._deferred_lock.release()
                        self.assertFalse(acquired, "first writer unlocked after its snapshot")
                        two.start()
                    finally:
                        release.set()
                        one.join(4)
                        if two.ident is not None:
                            two.join(4)
                self.assertFalse(one.is_alive() or two.is_alive())
                self.assertEqual(writer_errors, [])
                self.assertEqual(strict_results, [True])
                self.assertEqual(snapshots, [["A"], ["A", "B"]])
                restarted, _, _, _ = flip._flip_core("sent")
                restarted._held_path = core._held_path
                self.assertEqual(restarted._load_held_entries(), 2)
                self.assertEqual(set(restarted._held_entries), {opening.intent_id, "second"})
