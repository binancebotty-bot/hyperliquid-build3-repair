import os, tempfile, unittest
from pathlib import Path
os.environ.update({"HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(), "HL_LIVE_ENV_FILE": "missing.env", "HL_LIVE_SCOPE_SWEEP_THREAD": "0"})
import HL_Live_Copy_Service_Core as c
from test_core_crash_recovery_real_dedupe import make_core, fill_for


class CopyFillOutcomeIsPersisted(unittest.TestCase):
    """Production wiring only: a real LiveCopyCore builds its own matcher and dedupe store; nothing is patched."""

    def test_copy_fill_id_is_confirmed_after_its_outcome(self):
        core = c.LiveCopyCore(source_csv=Path(tempfile.mkdtemp()) / "none.csv")
        cf = {"oid": "review-cp-1", "coin": "BTC", "side": "B", "sz": "0.1", "px": "100", "tid": "1", "time": 1}
        cid = core.matcher.copy_fill_id(cf)
        self.assertTrue(core.dedupe.accept_copy(cid))
        self.assertIn(cid, core.dedupe._pending_copy)
        core.matcher.match_and_apply(cf, {})  # no matching intent: an outcome row is written, then the id is confirmed
        self.assertNotIn(cid, core.dedupe._pending_copy, "copy fill id stayed pending: it would never be persisted")
        self.assertIn(cid, core.dedupe.processed_copy)


class ExceptionAfterIntentWrite(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def test_exception_after_intent_write_takes_the_terminal_path_and_never_resends(self):
        import threading, time
        fill = fill_for("review-after-intent", "BUY", "Open Long", "4")
        sent = []
        core = make_core(self.d, sent)
        core.dedupe.live_start_ms = 1  # a post-start fill: its intent is written, then the send step fails
        # deferral machinery: a live thread stands in so no retry thread starts; the defer path would release the id
        core._deferred_lock = threading.Lock()
        core._deferred = {}
        core._deferred_thread = threading.Thread(target=time.sleep, args=(60,), daemon=True)
        core._deferred_thread.start()
        rows = []
        def recording_append(kind, *a, **k):
            if kind in ("SEND_TERMINAL", "REPLAY_DEFERRED"):
                rows.append((kind, a[0] if a else ""))
        def boom(*a, **k):
            raise RuntimeError("boom after intent write")
        core.sender.send_if_allowed = boom
        core.audit.append_reconciliation = recording_append
        result = core._process_leader_fill_inner(fill, None, "")
        self.assertEqual(result[1], "SEND_EXCEPTION", "the send step fails after the intent write and is handled, not raised")
        self.assertIn(("SEND_TERMINAL", "BLOCKED_SEND_EXCEPTION"), rows,
                      "a failed send after the intent write must leave a terminal row")
        self.assertNotIn(("REPLAY_DEFERRED", "REPLAY_DEFERRED_PROCESS_EXCEPTION"), rows, "must not be deferred for re-offer")
        self.assertIn(fill.leader_fill_id, core.dedupe.processed)
        core.dedupe.flush_jsonl()
        # a pre-attempt exception is not made durable in the dedupe store (reviewer B); the decision is on disk as a
        # SEND_TERMINAL row, which the real startup guard reads back: the fill is never resent
        orig_recon = c.RECONCILIATION_CSV
        c.RECONCILIATION_CSV = self.d / "reconciliation.csv"
        try:
            c.append_csv(c.RECONCILIATION_CSV, c.RECONCILIATION_FIELDS,
                         {**{k: "" for k in c.RECONCILIATION_FIELDS}, "event": "SEND_TERMINAL",
                          "status": "BLOCKED_SEND_EXCEPTION", "leader_fill_id": fill.leader_fill_id})
            restarted = make_core(self.d, sent)
            restarted._idem_accepted = set()
            restarted._seed_idem_from_disk()
            restarted._process_leader_fill_inner(fill, None, "")
        finally:
            c.RECONCILIATION_CSV = orig_recon
        self.assertEqual(sent, [], "nothing sent: the terminal row blocks replay after restart")


class ReleaseRules(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def test_released_exit_id_is_offered_again(self):
        st = c.DedupeStore({}, state_dir=self.d)
        st.processed.add("review-exit-1")  # exits and reduces enter processed directly and are never confirmed
        st.release_leader("review-exit-1")
        self.assertNotIn("review-exit-1", st.processed)
        self.assertTrue(st.accept_leader("review-exit-1"), "a close must be re-attempted")

    def test_released_confirmed_entry_id_is_kept(self):
        st = c.DedupeStore({}, state_dir=self.d)
        self.assertTrue(st.accept_leader("review-entry-1"))
        st.confirm_leader("review-entry-1")
        st.release_leader("review-entry-1")
        st.flush_jsonl()
        self.assertIn("review-entry-1", st.processed)
        self.assertIn("review-entry-1", c.DedupeStore({}, state_dir=self.d).processed)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(__import__(__name__))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
