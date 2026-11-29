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

    def test_exception_after_intent_write_never_releases_or_resends(self):
        fill = fill_for("review-after-intent", "BUY", "Open Long", "4")
        sent = []
        core = make_core(self.d, sent)
        core.dedupe.live_start_ms = 1 << 62  # every fill is "pre-cutover": the code after the intent write raises
        terminal = []
        def raising_append(kind, *a, **k):
            if kind == "SEND_TERMINAL" and a and a[0] == "PRE_CUTOVER_NOT_SENT":
                raise RuntimeError("boom after intent write")
            if kind == "SEND_TERMINAL":
                terminal.append(a[0] if a else k.get("terminal_state"))
        core.audit.append_reconciliation = raising_append
        with self.assertRaises(RuntimeError):
            core._process_leader_fill_inner(fill, None, "")
        self.assertIn(fill.leader_fill_id, core.dedupe.processed)
        core._terminal_after_exception(fill, RuntimeError("boom after intent write"))  # what the wrapper does next
        self.assertIn("BLOCKED_PROCESS_EXCEPTION", terminal, "a terminal row must be written")
        self.assertIn(fill.leader_fill_id, core.dedupe.processed, "confirmed id must not be released")
        core.dedupe.flush_jsonl()
        restarted = make_core(self.d, sent)
        self.assertFalse(restarted.dedupe.accept_leader(fill.leader_fill_id), "after restart the intent owns the fill")
        self.assertEqual(sent, [], "nothing sent")

    def test_release_after_confirm_is_a_no_op_on_disk(self):
        st = c.DedupeStore({}, state_dir=Path(tempfile.mkdtemp()))
        self.assertTrue(st.accept_leader("review-fill-2"))
        st.confirm_leader("review-fill-2")
        st.release_leader("review-fill-2")
        st.flush_jsonl()
        again = c.DedupeStore({}, state_dir=st._state_dir)
        self.assertIn("review-fill-2", again.processed)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(__import__(__name__))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
