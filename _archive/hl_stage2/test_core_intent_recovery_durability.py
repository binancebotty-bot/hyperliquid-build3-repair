"""Offline crash/rollback proof using real DedupeStore and synthetic fill I/O."""
import json
import os
import threading
from unittest.mock import patch

import test_core_review_b_round4 as round4

c = round4.c
W = round4.W


class Durability(round4.Round4):
    def stage(self, store, fid, ts):
        self.assertTrue(store.accept_leader(fid, W, ts))
        store.confirm_leader(fid, durable=False)
        store.persist_leader(fid)

    def test_fsync_failure_recovers_from_persisted_service_state_and_cursor(self):
        now, overlap, margin = 2_000_000, 30_000, 600_000
        fill_ts, cursor = now - 60_000, now - 20_000
        fid = "intent-fsync-reload"
        service_path = self.d / "service.json"
        core_path = self.d / "runtime.json"
        ids_path = self.d / c.DEDUPE_IDS_JSONL_NAME
        self._intent(fid, fill_ts, fill_ts + 2_000)
        c.SEND_ATTEMPTS_CSV.write_text(",".join(c.SEND_ATTEMPT_FIELDS) + "\n", encoding="utf-8")
        store = c.DedupeStore({"live_start_ms": 1}, state_dir=self.d)
        self.stage(store, fid, fill_ts)
        fsync = os.fsync
        fault_calls = []

        def fail_target_once(fd):
            st = ids_path.stat()
            desc = os.fstat(fd)
            if (desc.st_dev, desc.st_ino) == (st.st_dev, st.st_ino) and not fault_calls:
                fault_calls.append(fd)
                raise OSError(5, "synthetic dedupe fsync failure")
            return fsync(fd)

        with patch.object(os, "fsync", fail_target_once):
            store.flush_jsonl()

        self.assertEqual(len(fault_calls), 1)
        self.assertNotIn(fid, ids_path.read_text(encoding="utf-8"))
        self.assertEqual(store._jsonl_new_leader, [fid])
        self.assertEqual(store._undecided.get(fid), (W.lower(), fill_ts))
        exported = store.export()
        self.assertEqual(exported["dedupe_jsonl_flush_failures"], 1)
        self.assertNotIn(fid, exported["processed_leader_fill_ids"])
        c.atomic_write_json(service_path, {"live_start_ms": 2})
        c.atomic_write_json(core_path, exported)
        c.persist_leader_poll_cursors(core_path, {W: cursor}, [W], "POLL_OK", now)
        sent = []
        with patch.multiple(c, SERVICE_STATE_FILE=service_path, CORE_RUNTIME_STATE_FILE=core_path,
                            INTENT_RECOVERY_MARGIN_MS=margin):
            loaded_service = c.load_json(c.SERVICE_STATE_FILE, {})
            loaded_core = c.load_json(c.CORE_RUNTIME_STATE_FILE, {})
            loaded_cursor = c.read_leader_poll_cursors(loaded_core)[W.lower()]
            self.assertEqual(loaded_cursor, cursor)
            unrewound = c.leader_poll_start_ms(loaded_cursor, now, overlap, c.POLL_WINDOW_MS, c.POLL_OVERLAP_MS, 0)
            self.assertEqual(unrewound, now - 50_000)
            fill = c.LeaderFill(fid, W, "BTC", "BUY", 100.0, 6.0, fill_ts, "TEST", 0,
                                {"startPosition": "4", "dir": "Open Long"})
            poll = lambda start: [fill] if start <= fill.timestamp_ms <= now else []
            self.assertEqual(poll(unrewound), [])
            restarted = round4._ready(round4.R.make_core(self.d, sent))
            restarted.dedupe = c.DedupeStore({**loaded_service, **loaded_core}, state_dir=core_path.parent)
            self.assertEqual(restarted.dedupe.live_start_ms, 1)
            self.assertNotIn(fid, restarted.dedupe.processed)
            restarted._seed_idem_from_disk()
            restarted._seed_intent_recovery_from_disk()
            self.assertNotIn(fid, restarted._ambiguous_fills)
            self.assertEqual(restarted._intent_recovery_floor[W.lower()], fill_ts - margin)
            rewind = restarted.restart_poll_cursor(W, loaded_cursor)
            start = c.leader_poll_start_ms(rewind, now, overlap, c.POLL_WINDOW_MS, c.POLL_OVERLAP_MS, 0)
            self.assertEqual(start, fill_ts - margin - overlap)
            self.assertEqual(len(poll(start)), 1)
            for _ in range(2):
                for offered in poll(start):
                    restarted._process_leader_fill_inner(offered, None, "")
            self.assertEqual(len(sent), 1)
            self.assertEqual([json.loads(line)["id"] for line in ids_path.read_text().splitlines()], [fid])
            fresh = c.DedupeStore({**loaded_service, **loaded_core}, state_dir=core_path.parent)
            self.assertFalse(fresh.accept_leader(fid, W, fill_ts))

    def test_failed_flush_does_not_erase_another_threads_durable_batch(self):
        store = c.DedupeStore({}, state_dir=self.d)
        ids_path = self.d / c.DEDUPE_IDS_JSONL_NAME
        self.stage(store, "S", 1)
        store.flush_jsonl()
        a_fault, release_a = threading.Event(), threading.Event()
        b_entry, b_return = threading.Event(), threading.Event()
        names = ("dedupe-fixture-A", "dedupe-fixture-B")
        errors, trace, synced = [], [], []
        real_fsync, real_log = os.fsync, c.log_error

        def raw_ids():
            return [json.loads(line)["id"] for line in ids_path.read_text().splitlines()]

        def fsync(fd):
            s, f = ids_path.stat(), os.fstat(fd)
            t = threading.current_thread().name
            matched = t in names and (s.st_dev, s.st_ino) == (f.st_dev, f.st_ino)
            if matched and t == names[0] and not a_fault.is_set():
                raise OSError(5, "synthetic fsync failure in batch A")
            result = real_fsync(fd)
            if matched:
                synced.append(t)
            return result

        def log(tag, exc):
            if tag == "dedupe_flush_jsonl" and threading.current_thread().name == names[0]:
                trace.append("A-at-rollback")
                a_fault.set()
                if not release_a.wait(8):
                    errors.append("timed out waiting to release A")
                return
            real_log(tag, exc)

        def flush(fid, ts):
            try:
                self.stage(store, fid, ts)
                if fid == "B":
                    trace.append("B-flush-entry")
                    b_entry.set()
                store.flush_jsonl()
                trace.append(f"{fid}-returned")
            except BaseException as exc:
                errors.append(repr(exc))
            finally:
                if fid == "B":
                    b_return.set()

        a = threading.Thread(target=flush, args=("A", 2), name=names[0], daemon=True)
        b = threading.Thread(target=flush, args=("B", 3), name=names[1], daemon=True)
        with patch.object(os, "fsync", fsync), patch.object(c, "log_error", log), patch.object(c, "DEDUPE_JSONL_COMPACT_LINES", 100_000):
            a.start()
            try:
                self.assertTrue(a_fault.wait(4), trace)
                b.start()
                self.assertTrue(b_entry.wait(4), (trace, errors))
                # The baseline returns here, proving B actually fsynced before A rolls back.
                # The new serializer waits; this bounded observation is not evidence of success.
                if b_return.wait(1):
                    self.assertIn(names[1], synced, (trace, errors, synced))
                    self.assertEqual(raw_ids().count("B"), 1, (trace, raw_ids()))
                    self.assertNotIn("B", store._undecided)
                    self.assertNotIn("B", store._jsonl_new_leader)
            finally:
                release_a.set()
                a.join(4)
                if b.ident is not None:
                    b.join(4)
        evidence = (trace, errors, synced, raw_ids(), store._undecided, store._jsonl_new_leader)
        self.assertFalse(a.is_alive() or b.is_alive(), evidence)
        self.assertEqual(errors, [], evidence)
        self.assertTrue(b_return.is_set(), evidence)
        self.assertIn(names[1], synced, evidence)
        self.assertEqual(store.export()["dedupe_jsonl_flush_failures"], 1, evidence)
        self.assertEqual(raw_ids().count("S"), 1, evidence)
        self.assertEqual(raw_ids().count("B"), 1, evidence)
        fresh = c.DedupeStore({}, state_dir=self.d)
        self.assertFalse(fresh.accept_leader("S", W, 1), evidence)
        self.assertFalse(fresh.accept_leader("B", W, 3), evidence)
        self.assertNotIn("B", store._undecided, evidence)
        self.assertNotIn("B", store._jsonl_new_leader, evidence)
        if "A" not in raw_ids():
            self.assertEqual(store._undecided.get("A"), (W.lower(), 2), evidence)
            self.assertEqual(store._jsonl_new_leader.count("A"), 1, evidence)
            self.assertTrue(fresh.accept_leader("A", W, 2), evidence)
            store.flush_jsonl()
        self.assertCountEqual(raw_ids(), ["S", "A", "B"])
        self.assertEqual(store._undecided, {})
        self.assertEqual(store._jsonl_new_leader, [])
        fresh = c.DedupeStore({}, state_dir=self.d)
        self.assertEqual(fresh.processed, {"S", "A", "B"})

    def test_compaction_does_not_publish_the_next_unflushed_batch(self):
        store = c.DedupeStore({}, state_dir=self.d)
        ids_path = self.d / c.DEDUPE_IDS_JSONL_NAME
        self.stage(store, "before", 1)

        def stage_during_compaction(path, leader_ids, copy_ids):
            # Model exactly the permitted staging point after fsync, before compaction.
            self.stage(store, "next_leader", 2)
            self.assertTrue(store.accept_copy("next_copy"))
            store.confirm_copy("next_copy")
            store._compact_jsonl(path, leader_ids, copy_ids)

        with patch.object(store, "_maybe_compact_jsonl", stage_during_compaction):
            store.flush_jsonl()
        fresh = c.DedupeStore({}, state_dir=self.d)
        self.assertEqual(fresh.processed, {"before"})
        self.assertEqual(fresh.processed_copy, set())
        self.assertEqual(store._undecided.get("next_leader"), (W.lower(), 2))
        store.flush_jsonl()
        persisted = [json.loads(line)["id"] for line in ids_path.read_text().splitlines()]
        self.assertCountEqual(persisted, ["before", "next_leader", "next_copy"])

    def test_nonpositive_terminal_labels_do_not_suppress_intent_only_replay(self):
        blocked_statuses = ("SEND_REJECTED", "HELD_ENTRY_ALREADY_SENT",
                            "SENDER_KEY_NOT_VALID_ON_FOLLOWER_NETWORK", "RESTING_ENTRY_FILLED_AFTER_LEADER_REDUCED")
        for status in blocked_statuses:
            with self.subTest(status=status):
                now = c.utc_now_ms()
                fill_ts = now - 60_000
                fid = status.lower()
                self._intent(fid, fill_ts, fill_ts + 2000)
                self._terminal(fid, status)
                c.SEND_ATTEMPTS_CSV.write_text(",".join(c.SEND_ATTEMPT_FIELDS) + "\n", encoding="utf-8")
                sent = []
                restarted = round4._ready(round4.R.make_core(self.d, sent))
                restarted._seed_idem_from_disk()
                restarted._seed_intent_recovery_from_disk()
                self.assertNotIn(fid, restarted._idem_accepted)
                self.assertIn(W.lower(), restarted._intent_recovery_floor)
                self.assertNotIn(fid, restarted._ambiguous_fills)
