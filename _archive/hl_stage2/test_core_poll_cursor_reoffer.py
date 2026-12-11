import unittest, tempfile, threading
from pathlib import Path
from test_core_proportional_reduction import W
import test_core_crash_recovery_real_dedupe as R  # real DedupeStore + crash stubs; also seeds the live-cycle env


class PollCursorReoffer(unittest.TestCase):
    """A saved leader poll cursor must never move past a fill that is accepted but not yet durably decided: after a crash the
    poll has to re-read that fill. Red before the fix: the cursor moved past the fill once its send decision was taken."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def _cursor_ready(self, core):
        core._pending_ts = {}
        core._queued_lock = threading.Lock()
        core._deferred = {}
        core._deferred_lock = threading.Lock()
        return core

    def test_crash_before_wire_keeps_cursor_at_or_before_fill(self):
        fill = R.fill_for("crash-cursor", "BUY", "Open Long", "4")
        sent = []
        core = self._cursor_ready(R.make_core(self.d, sent, crash_at="send"))
        with self.assertRaises(R.CrashNow):
            core._process_leader_fill_inner(fill, None, "")
        core.dedupe.flush_jsonl()
        proposed = fill.timestamp_ms + 60_000
        self.assertLessEqual(core.leader_cursor_next(R.W, proposed), fill.timestamp_ms,
                             "cursor must not pass a fill that has no durable decision: restart must re-read it")

    def test_decided_fill_releases_cursor_control(self):
        fill = R.fill_for("decided-cursor", "BUY", "Open Long", "4")
        sent = []
        core = self._cursor_ready(R.make_core(self.d, sent))
        core._process_leader_fill_inner(fill, None, "")
        proposed = fill.timestamp_ms + 60_000
        self.assertEqual(core.leader_cursor_next(R.W, proposed), proposed, "a durably decided fill does not hold the cursor")

class PendingSendOnDisk(unittest.TestCase):
    """Reviewer (a): the replay block comes from a REAL send-attempt row written to disk and read back by the real startup seed,
    not from a substituted list."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def test_attempt_row_on_disk_blocks_replay_after_real_startup_seed(self):
        import HL_Live_Copy_Service_Core as c
        fill = R.fill_for("disk-pending", "BUY", "Open Long", "4")
        attempts_csv = self.d / "send_attempts.csv"
        orig = c.SEND_ATTEMPTS_CSV
        c.SEND_ATTEMPTS_CSV = attempts_csv
        try:
            row = {k: "" for k in c.SEND_ATTEMPT_FIELDS}
            row.update({"attempt_id": "att-1", "leader_fill_id": fill.leader_fill_id, "terminal_state": "PENDING_SEND"})
            c.append_csv(attempts_csv, c.SEND_ATTEMPT_FIELDS, row)  # the pending_send row, written before the wire call
            sent = []
            restarted = self._cursor_ready(R.make_core(self.d, sent))
            restarted._idem_accepted = set()
            restarted._seed_idem_from_disk()  # the real startup seed reads the file back
            restarted._process_leader_fill_inner(fill, None, "")
            self.assertEqual(sent, [], "a durable attempt row blocks replay: SEND_OUTCOME_UNKNOWN, zero sends")
        finally:
            c.SEND_ATTEMPTS_CSV = orig

    _cursor_ready = PollCursorReoffer._cursor_ready

class IntentOnlyRestartRecovery(unittest.TestCase):
    """Reviewer (c): a persisted cursor already past an intent-only fill must not hide it. The restart poll starts from the
    intent-only floor, a range-filtering fake exchange returns the fill, and exactly one order goes out. Control: a durable
    pending_send row for the same fill keeps the send count at zero."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def _run(self, with_attempt: bool):
        import HL_Live_Copy_Service_Core as c
        now = c.utc_now_ms()
        T = now - 60_000                 # the leader fill
        cursor = now - 20_000            # persisted cursor already past the fill (start = cursor - overlap > T)
        intents_csv = self.d / "order_intents.csv"
        attempts_csv = self.d / "send_attempts.csv"
        orig = (c.ORDER_INTENTS_CSV, c.SEND_ATTEMPTS_CSV)
        c.ORDER_INTENTS_CSV, c.SEND_ATTEMPTS_CSV = intents_csv, attempts_csv
        try:
            fid = "restart-intent-only"
            # the intent journal row written before the crash (real CSV, read back at startup)
            irow = {k: "" for k in c.ORDER_INTENT_FIELDS}
            irow.update({"intent_id": "i-1", "leader_fill_id": fid, "leader_wallet": W, "coin": "BTC",
                         "created_at_ms": str(T + 2_000), "notes": "lifecycle=ADD"})
            c.append_csv(intents_csv, c.ORDER_INTENT_FIELDS, irow)
            attempts_csv.touch()  # an existing attempt history with no rows is evidence of zero attempts
            if with_attempt:
                arow = {k: "" for k in c.SEND_ATTEMPT_FIELDS}
                arow.update({"attempt_id": "att-1", "leader_fill_id": fid, "terminal_state": "PENDING_SEND"})
                c.append_csv(attempts_csv, c.SEND_ATTEMPT_FIELDS, arow)
            fill = c.LeaderFill(fid, W, "BTC", "BUY", 100.0, 6.0, T, "TEST", 0,
                                {"startPosition": "4", "dir": "Open Long"})
            exchange = [fill]            # the fake exchange's history for this wallet

            sent = []
            restarted = self._cursor_ready(R.make_core(self.d, sent))
            restarted._seed_idem_from_disk()  # real startup seeds the replay guard from the attempt rows on disk
            restarted._seed_intent_recovery_from_disk()

            # range-filtering fake poll with the real start computation for the persisted cursor
            def poll(w, start_ms, end_ms=None):
                return [f for f in exchange if start_ms <= f.timestamp_ms <= (end_ms or now)], "POLL_OK"
            restarted.ingestor = type("Ingestor", (), {"poll_hyperliquid_fills": staticmethod(poll)})()
            start = c.leader_poll_start_ms(restarted.restart_poll_cursor(W, cursor), now,
                                           c.LEADER_POLL_OVERLAP_MS, c.POLL_WINDOW_MS, c.POLL_OVERLAP_MS, 0)
            fills, _status = restarted.ingestor.poll_hyperliquid_fills(W, start, now)
            for f in fills:
                restarted._process_leader_fill_inner(f, None, "")
            return sent, [f.leader_fill_id for f in fills]
        finally:
            c.ORDER_INTENTS_CSV, c.SEND_ATTEMPTS_CSV = orig

    _cursor_ready = PollCursorReoffer._cursor_ready

    def test_intent_only_fill_is_recovered_exactly_once(self):
        sent, polled = self._run(with_attempt=False)
        self.assertEqual(polled, ["restart-intent-only"], "the restart poll must re-read the intent-only fill")
        self.assertEqual(len(sent), 1, "intent-only fill recovers as unsent: exactly one execution")

    def test_pending_send_control_stays_at_zero_sends(self):
        sent, _polled = self._run(with_attempt=True)
        self.assertEqual(sent, [], "a durable pending_send row keeps the send count at zero")

class ReviewBRecovery(unittest.TestCase):
    """Reviewer B: no durable record on a pre-attempt exception; a failed JSONL write keeps the cursor pinned; a SEND_TERMINAL row
    excludes the restart recovery; a rotated attempt file still blocks replay. Real CSVs on disk throughout."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def _paths(self, c):
        names = ("ORDER_INTENTS_CSV", "SEND_ATTEMPTS_CSV", "RECONCILIATION_CSV")
        orig = {n: getattr(c, n) for n in names}
        for n in names:
            setattr(c, n, self.d / (n.lower() + ".csv"))
        return orig

    def _restore(self, c, orig):
        for n, v in orig.items():
            setattr(c, n, v)

    def _intent(self, c, fid, ts):
        row = {k: "" for k in c.ORDER_INTENT_FIELDS}
        row.update({"intent_id": "i-" + fid, "leader_fill_id": fid, "leader_wallet": W, "coin": "BTC",
                    "created_at_ms": str(ts + 2_000), "notes": "lifecycle=ADD"})
        c.append_csv(c.ORDER_INTENTS_CSV, c.ORDER_INTENT_FIELDS, row)

    def test_pre_attempt_exception_is_not_made_durable(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            fill = R.fill_for("pre-attempt-exc", "BUY", "Open Long", "4")
            sent = []
            core = self._cursor_ready(R.make_core(self.d, sent))
            class Raising:
                def resting_entries_against(self, _f): return []
                def cancel_resting_entries_against(self, _f): return []
                def send_if_allowed(self, intent, _r): raise ValueError("pre-wire failure before any attempt row")
            core.sender = Raising()
            core._process_leader_fill_inner(fill, None, "")
            core.dedupe.flush_jsonl()
            jsonl = self.d / c.DEDUPE_IDS_JSONL_NAME
            text = jsonl.read_text(encoding="utf-8") if jsonl.exists() else ""
            self.assertNotIn("pre-attempt-exc", text, "a pre-attempt exception must not make the fill id durable")
        finally:
            self._restore(c, orig)

    def test_failed_jsonl_write_keeps_cursor_pinned(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            fill = R.fill_for("failed-write", "BUY", "Open Long", "4")
            sent = []
            core = self._cursor_ready(R.make_core(self.d, sent))
            (self.d / c.DEDUPE_IDS_JSONL_NAME).mkdir()  # injected disk failure: the JSONL append cannot open
            core._process_leader_fill_inner(fill, None, "")  # BLOCKED send, decision taken in memory
            core.dedupe.flush_jsonl()
            self.assertLessEqual(core.leader_cursor_next(W, fill.timestamp_ms + 60_000), fill.timestamp_ms,
                                 "no durable acknowledgement: the cursor stays pinned at the fill")
        finally:
            self._restore(c, orig)

    def test_terminal_row_excludes_restart_recovery(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            now = c.utc_now_ms(); T = now - 60_000
            fid = "blocked-then-restart"
            self._intent(c, fid, T)
            row = {k: "" for k in c.RECONCILIATION_FIELDS}
            row.update({"event": "SEND_TERMINAL", "status": "BLOCKED_TEST", "leader_fill_id": fid, "leader_wallet": W,
                        "created_at_ms": str(T + 3_000)})
            c.append_csv(c.RECONCILIATION_CSV, c.RECONCILIATION_FIELDS, row)  # the decision is on record: no replay
            sent = []
            restarted = self._cursor_ready(R.make_core(self.d, sent))
            restarted._seed_idem_from_disk()
            restarted._seed_intent_recovery_from_disk()
            fill = c.LeaderFill(fid, W, "BTC", "BUY", 100.0, 6.0, T, "TEST", 0, {"startPosition": "4", "dir": "Open Long"})
            restarted._process_leader_fill_inner(fill, None, "")
            self.assertEqual(sent, [], "a fill with a terminal row is never replayed")
        finally:
            self._restore(c, orig)

    def test_rotated_attempt_file_blocks_replay(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            fill = R.fill_for("rotated-attempt", "BUY", "Open Long", "4")
            row = {k: "" for k in c.SEND_ATTEMPT_FIELDS}
            row.update({"attempt_id": "att-r", "leader_fill_id": fill.leader_fill_id, "terminal_state": "PENDING_SEND"})
            c.append_csv(c.SEND_ATTEMPTS_CSV, c.SEND_ATTEMPT_FIELDS, row)
            c._rotate_audit_file(c.SEND_ATTEMPTS_CSV)  # the attempt now lives in a rotated copy
            sent = []
            restarted = self._cursor_ready(R.make_core(self.d, sent))
            restarted._idem_accepted = set()
            restarted._seed_idem_from_disk()
            restarted._process_leader_fill_inner(fill, None, "")
            self.assertEqual(sent, [], "an attempt in a rotated file still blocks replay")
        finally:
            self._restore(c, orig)

    _cursor_ready = PollCursorReoffer._cursor_ready

class DiskFullThenRestart(unittest.TestCase):
    """Proof: the intent is on disk, the send raises before any attempt row, and the terminal row write fails with ENOSPC.
    Nothing durable records a decision, so the restart poll re-reads the fill and it is sent exactly once."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    @staticmethod
    def _ready(core):
        return PollCursorReoffer._cursor_ready(None, core)

    def test_disk_full_on_terminal_write_then_restart_recovers_once(self):
        import errno
        import HL_Live_Copy_Service_Core as c
        now = c.utc_now_ms(); T = now - 60_000; cursor = now - 20_000
        intents_csv, attempts_csv, recon_csv = (self.d / "order_intents.csv", self.d / "send_attempts.csv", self.d / "reconciliation.csv")
        orig = (c.ORDER_INTENTS_CSV, c.SEND_ATTEMPTS_CSV, c.RECONCILIATION_CSV)
        c.ORDER_INTENTS_CSV, c.SEND_ATTEMPTS_CSV, c.RECONCILIATION_CSV = intents_csv, attempts_csv, recon_csv
        try:
            fid = "disk-full-intent"
            fill = c.LeaderFill(fid, W, "BTC", "BUY", 100.0, 6.0, T, "TEST", 0, {"startPosition": "4", "dir": "Open Long"})
            irow = {k: "" for k in c.ORDER_INTENT_FIELDS}
            irow.update({"intent_id": "i-df", "leader_fill_id": fid, "leader_wallet": W, "coin": "BTC",
                         "created_at_ms": str(T + 2_000), "notes": "lifecycle=ADD"})
            c.append_csv(intents_csv, c.ORDER_INTENT_FIELDS, irow)  # the intent journal row, real file
            attempts_csv.touch()  # existing, empty attempt history

            sent0 = []
            first = self._ready(R.make_core(self.d, sent0))
            class PreAttemptFailure:
                def resting_entries_against(self, _f): return []
                def cancel_resting_entries_against(self, _f): return []
                def send_if_allowed(self, intent, _r): raise ValueError("failure before the attempt row")
            first.sender = PreAttemptFailure()
            def enospc(kind, *a, **k):
                if kind == "SEND_TERMINAL":
                    raise OSError(errno.ENOSPC, "No space left on device")  # disk-full injection on the decision write
            first.audit.append_reconciliation = enospc
            first._process_leader_fill_inner(fill, None, "")  # handled, not raised; the terminal write failed
            first.dedupe.flush_jsonl()
            jsonl = self.d / c.DEDUPE_IDS_JSONL_NAME
            self.assertFalse(jsonl.exists() and fid in jsonl.read_text(encoding="utf-8"), "nothing durable records a decision")
            self.assertEqual(sent0, [])

            sent = []
            restarted = self._ready(R.make_core(self.d, sent))
            restarted._seed_idem_from_disk()
            restarted._seed_intent_recovery_from_disk()
            def poll(w, start_ms, end_ms=None):
                return [f for f in [fill] if start_ms <= f.timestamp_ms <= (end_ms or now)], "POLL_OK"
            restarted.ingestor = type("Ingestor", (), {"poll_hyperliquid_fills": staticmethod(poll)})()
            start = c.leader_poll_start_ms(restarted.restart_poll_cursor(W, cursor), now,
                                           c.LEADER_POLL_OVERLAP_MS, c.POLL_WINDOW_MS, c.POLL_OVERLAP_MS, 0)
            fills, _status = restarted.ingestor.poll_hyperliquid_fills(W, start, now)
            for f in fills:
                restarted._process_leader_fill_inner(f, None, "")
            self.assertEqual(len(sent), 1, "intent-only after a failed terminal write: recovered exactly once")
        finally:
            c.ORDER_INTENTS_CSV, c.SEND_ATTEMPTS_CSV, c.RECONCILIATION_CSV = orig

class ReviewBFloorAndAmbiguity(unittest.TestCase):
    """Reviewer B (e62089e7): the floor is the fill's own time, not the intent time minus a margin; missing or unreadable attempt
    evidence is an ambiguity hold (SEND_OUTCOME_UNKNOWN, zero sends), never proof of unsent; a failed fsync keeps the pin."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def _paths(self, c):
        names = ("ORDER_INTENTS_CSV", "SEND_ATTEMPTS_CSV", "RECONCILIATION_CSV")
        orig = {n: getattr(c, n) for n in names}
        for n in names:
            setattr(c, n, self.d / (n.lower() + ".csv"))
        return orig

    def _recover(self, c, fid, T, created, now, cursor, sent, poll_out, evidence=True):
        irow = {k: "" for k in c.ORDER_INTENT_FIELDS}
        irow.update({"intent_id": "i-" + fid, "leader_fill_id": fid, "leader_wallet": W, "coin": "BTC",
                     "created_at_ms": str(created), "notes": f"lifecycle=ADD;leader_fill_ts_ms={T}"})
        c.append_csv(c.ORDER_INTENTS_CSV, c.ORDER_INTENT_FIELDS, irow)
        fill = c.LeaderFill(fid, W, "BTC", "BUY", 100.0, 6.0, T, "TEST", 0, {"startPosition": "4", "dir": "Open Long"})
        if evidence:
            c.SEND_ATTEMPTS_CSV.touch()  # existing, empty attempt history
        restarted = PollCursorReoffer._cursor_ready(None, R.make_core(self.d, sent))
        restarted._seed_idem_from_disk()
        restarted._seed_intent_recovery_from_disk()
        def poll(w, start_ms, end_ms=None):
            poll_out.append(start_ms)
            return [f for f in [fill] if start_ms <= f.timestamp_ms <= (end_ms or now)], "POLL_OK"
        restarted.ingestor = type("Ingestor", (), {"poll_hyperliquid_fills": staticmethod(poll)})()
        start = c.leader_poll_start_ms(restarted.restart_poll_cursor(W, cursor), now,
                                       c.LEADER_POLL_OVERLAP_MS, c.POLL_WINDOW_MS, c.POLL_OVERLAP_MS, 0)
        fills, _s = restarted.ingestor.poll_hyperliquid_fills(W, start, now)
        for f in fills:
            restarted._process_leader_fill_inner(f, None, "")
        return fills

    def test_old_fill_is_floored_at_its_own_time(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            now = c.utc_now_ms(); T = now - 3 * 3600_000          # fill three hours old
            created = T + 20 * 60_000                             # intent written 20 min after the fill (backlog)
            sent = []
            fills = self._recover(c, "old-fill", T, created, now, now - 3600_000, sent, [], evidence=True)
            self.assertEqual([f.leader_fill_id for f in fills], ["old-fill"], "re-read: the floor is the fill's own time")
            self.assertEqual(len(sent), 1)
        finally:
            for n, v in orig.items():
                setattr(c, n, v)

    def test_missing_attempt_evidence_is_an_ambiguity_hold(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            now = c.utc_now_ms(); T = now - 60_000
            sent = []
            self._recover(c, "no-evidence", T, T + 2000, now, now - 20_000, sent, [], evidence=False)  # no send_attempts file
            self.assertEqual(sent, [], "missing attempt evidence is not proof of unsent: zero sends")
            rows = list(c.iter_csv_rows(c.RECONCILIATION_CSV)) if c.RECONCILIATION_CSV.exists() else []
            self.assertTrue(any(r.get("event") == "SEND_OUTCOME_UNKNOWN" and r.get("leader_fill_id") == "no-evidence" for r in rows),
                            "the hold is recorded as SEND_OUTCOME_UNKNOWN")
        finally:
            for n, v in orig.items():
                setattr(c, n, v)

    def test_failed_fsync_keeps_the_cursor_pinned(self):
        import os as _os
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        real_fsync = _os.fsync
        try:
            fill = R.fill_for("fsync-fail", "BUY", "Open Long", "4")
            core = PollCursorReoffer._cursor_ready(None, R.make_core(self.d, []))
            def broken(_fd): raise OSError(5, "I/O error on fsync")
            c.os.fsync = broken
            core._process_leader_fill_inner(fill, None, "")
            core.dedupe.flush_jsonl()
            c.os.fsync = real_fsync
            self.assertLessEqual(core.leader_cursor_next(W, fill.timestamp_ms + 60_000), fill.timestamp_ms,
                                 "no durable acknowledgement after a failed fsync: the cursor stays pinned")
        finally:
            c.os.fsync = real_fsync
            for n, v in orig.items():
                setattr(c, n, v)


if __name__ == "__main__":
    suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(k) for k in (PollCursorReoffer, PendingSendOnDisk, IntentOnlyRestartRecovery, ReviewBRecovery, DiskFullThenRestart, ReviewBFloorAndAmbiguity)])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
