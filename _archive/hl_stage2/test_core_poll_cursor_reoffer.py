import unittest, tempfile, threading
from pathlib import Path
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


if __name__ == "__main__":
    suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(k) for k in (PollCursorReoffer, PendingSendOnDisk)])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
