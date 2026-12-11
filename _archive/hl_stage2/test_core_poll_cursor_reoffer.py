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


if __name__ == "__main__":
    suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(k) for k in (PollCursorReoffer, PendingSendOnDisk, IntentOnlyRestartRecovery)])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
