import unittest, tempfile, threading
from pathlib import Path
import test_core_crash_recovery_real_dedupe as R  # real DedupeStore + crash stubs; seeds the live-cycle env
from test_core_proportional_reduction import W


def _ready(core):
    core._pending_ts = {}
    core._queued_lock = threading.Lock()
    core._deferred = {}
    core._deferred_lock = threading.Lock()
    return core


def _recon_writer(c, sink_path):
    """Audit writer shaped like AuditLogWriter.append_reconciliation: real CSV rows on disk, not a recording stub."""
    def write(event, status, **kwargs):
        row = {k: "" for k in c.RECONCILIATION_FIELDS}
        row.update({"created_at": c.utc_now_iso(), "created_at_ms": c.utc_now_ms(), "event": event, "status": status})
        row.update({k: ("" if v is None else str(v)) for k, v in kwargs.items() if k in c.RECONCILIATION_FIELDS})
        c.append_csv(sink_path, c.RECONCILIATION_FIELDS, row)
    return write


class _Raising:
    def resting_entries_against(self, _f): return []
    def cancel_resting_entries_against(self, _f): return []
    def send_if_allowed(self, intent, _r): raise ValueError("pre-wire failure")


class BatchReviewB(unittest.TestCase):
    """One test per reviewer B item. Real CSVs on disk throughout."""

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

    def _intent(self, c, fid, T, created):
        irow = {k: "" for k in c.ORDER_INTENT_FIELDS}
        irow.update({"intent_id": "i-" + fid, "leader_fill_id": fid, "leader_wallet": W, "coin": "BTC",
                     "created_at_ms": str(created), "notes": f"lifecycle=ADD;leader_fill_ts_ms={T}"})
        c.append_csv(c.ORDER_INTENTS_CSV, c.ORDER_INTENT_FIELDS, irow)

    def _terminal(self, c, fid, status):
        c.append_csv(c.RECONCILIATION_CSV, c.RECONCILIATION_FIELDS,
                     {**{k: "" for k in c.RECONCILIATION_FIELDS}, "event": "SEND_TERMINAL", "status": status,
                      "leader_fill_id": fid, "leader_wallet": W})

    def _restart_poll(self, c, fid, T, cursor, now, sent, state=None):
        fill = c.LeaderFill(fid, W, "BTC", "BUY", 100.0, 6.0, T, "TEST", 0, {"startPosition": "4", "dir": "Open Long"})
        restarted = _ready(R.make_core(self.d, sent))
        if state is not None:
            restarted.dedupe = c.DedupeStore(state, state_dir=self.d)
        restarted._seed_idem_from_disk()
        restarted._seed_intent_recovery_from_disk()

        def poll(w, start_ms, end_ms=None):
            return [f for f in [fill] if start_ms <= f.timestamp_ms <= (end_ms or now)], "POLL_OK"
        restarted.ingestor = type("Ingestor", (), {"poll_hyperliquid_fills": staticmethod(poll)})()
        start = c.leader_poll_start_ms(restarted.restart_poll_cursor(W, cursor), now,
                                       c.LEADER_POLL_OVERLAP_MS, c.POLL_WINDOW_MS, c.POLL_OVERLAP_MS, 0)
        fills, _s = restarted.ingestor.poll_hyperliquid_fills(W, start, now)
        for f in fills:
            restarted._process_leader_fill_inner(f, None, "")
        return restarted

    def test_1_fault_terminal_row_is_not_final_and_positive_is(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            now = c.utc_now_ms(); T = now - 60_000
            self._intent(c, "fault-row", T, T + 2000)
            c.SEND_ATTEMPTS_CSV.touch()  # existing, empty attempt history: zero attempts on record
            self._terminal(c, "fault-row", "BLOCKED_SEND_EXCEPTION")
            sent = []
            self._restart_poll(c, "fault-row", T, now - 20_000, now, sent)
            self.assertEqual(len(sent), 1, "a pre-wire fault terminal row is not final: the fill stays recoverable")
            self._intent(c, "positive-row", T, T + 2000)
            # INVARIANT: only an allowlisted status is a positive disposition (round-4 review item 4)
            self._terminal(c, "positive-row", "MISSED_ENTRY_LEADER_ALREADY_CLOSED")
            sent2 = []
            self._restart_poll(c, "positive-row", T, now - 20_000, now, sent2)
            self.assertEqual(sent2, [], "a positive terminal disposition is final: never replayed")
        finally:
            self._restore(c, orig)

    def test_2_malformed_attempt_history_is_a_hold(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            now = c.utc_now_ms(); T = now - 60_000
            self._intent(c, "malformed", T, T + 2000)
            c.SEND_ATTEMPTS_CSV.write_bytes(b"\xff\xfe\x00 not a csv row \xc3\n")  # unreadable history
            sent = []
            self._restart_poll(c, "malformed", T, now - 20_000, now, sent)
            self.assertEqual(sent, [], "malformed attempt history is not proof of unsent: zero sends")
            rows = list(c.iter_csv_rows(c.RECONCILIATION_CSV)) if c.RECONCILIATION_CSV.exists() else []
            self.assertTrue(any(r.get("event") == "SEND_OUTCOME_UNKNOWN" and r.get("leader_fill_id") == "malformed" for r in rows))
        finally:
            self._restore(c, orig)

    def test_2b_pruned_attempt_history_is_a_hold(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        keep = c.AUDIT_ROTATE_KEEP
        try:
            now = c.utc_now_ms(); T = now - 3 * 3600_000       # an old intent-only fill
            self._intent(c, "pruned", T, T + 2000)
            old = {k: "" for k in c.SEND_ATTEMPT_FIELDS}
            old.update({"attempt_id": "a-old", "leader_fill_id": "other-old", "created_at_ms": str(now - 2 * 3600_000)})
            c.append_csv(c.SEND_ATTEMPTS_CSV, c.SEND_ATTEMPT_FIELDS, old)
            c.AUDIT_ROTATE_KEEP = 1
            c._rotate_audit_file(c.SEND_ATTEMPTS_CSV)           # one rotated copy: the retention limit is reached
            recent = {k: "" for k in c.SEND_ATTEMPT_FIELDS}
            recent.update({"attempt_id": "a-new", "leader_fill_id": "other-new", "created_at_ms": str(now - 3600_000)})
            c.append_csv(c.SEND_ATTEMPTS_CSV, c.SEND_ATTEMPT_FIELDS, recent)
            sent = []
            self._restart_poll(c, "pruned", T, now - 2 * 3600_000 - 20_000, now, sent)
            self.assertEqual(sent, [], "history older than the retained rows may be pruned: hold, zero sends")
        finally:
            c.AUDIT_ROTATE_KEEP = keep
            self._restore(c, orig)

    def test_3_direct_confirm_does_not_release_the_pin_before_flush(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            T = c.utc_now_ms() - 60_000
            core = _ready(R.make_core(self.d, []))
            core.dedupe.accept_leader("confirm-pin", W, T)
            core.dedupe.confirm_leader("confirm-pin")           # durable path, not yet written
            (self.d / c.DEDUPE_IDS_JSONL_NAME).mkdir()            # the write will fail
            core.dedupe.flush_jsonl()
            self.assertEqual(core.dedupe.undecided_floor(W), T, "the pin holds while the write is not durable (0 would mean released)")
        finally:
            self._restore(c, orig)

    def test_4_non_raising_audit_failure_does_not_persist(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            fill = R.fill_for("audit-fail", "BUY", "Open Long", "4")
            core = _ready(R.make_core(self.d, []))

            def broken(*_a, **_k): raise OSError(28, "No space left on device")
            core._append_send_terminal = broken
            core._process_leader_fill_inner(fill, None, "")    # the send returns BLOCKED; recording the decision fails
            core.dedupe.flush_jsonl()
            jsonl = self.d / c.DEDUPE_IDS_JSONL_NAME
            text = jsonl.read_text(encoding="utf-8") if jsonl.exists() else ""
            self.assertNotIn("audit-fail", text, "no durable decision when the audit row could not be written")
        finally:
            self._restore(c, orig)

    def test_5_raised_send_pin_released_after_its_real_terminal_row(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            fill = R.fill_for("raised-release", "BUY", "Open Long", "4")
            core = _ready(R.make_core(self.d, []))
            core.audit.append_reconciliation = _recon_writer(c, c.RECONCILIATION_CSV)  # real row shape on disk
            core.sender = _Raising()
            core._process_leader_fill_inner(fill, None, "")
            proposed = fill.timestamp_ms + 60_000
            self.assertEqual(core.leader_cursor_next(W, proposed), proposed, "the terminal row is recorded: the pin is released")
        finally:
            self._restore(c, orig)

    def test_6_export_publishes_only_durable_ids_and_restart_recovers_once(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            now = c.utc_now_ms(); T = now - 60_000
            fill = c.LeaderFill("export-fault", W, "BTC", "BUY", 100.0, 6.0, T, "TEST", 0,
                                {"startPosition": "4", "dir": "Open Long"})
            self._intent(c, "export-fault", T, T + 2000)
            c.SEND_ATTEMPTS_CSV.touch()  # existing, empty attempt history: zero attempts on record
            core = _ready(R.make_core(self.d, []))
            core.audit.append_reconciliation = _recon_writer(c, c.RECONCILIATION_CSV)
            core.sender = _Raising()
            (self.d / c.DEDUPE_IDS_JSONL_NAME).mkdir()           # the JSONL write fails
            core._process_leader_fill_inner(fill, None, "")
            core.dedupe.flush_jsonl()
            exported = core.dedupe.export()
            self.assertNotIn("export-fault", exported["processed_leader_fill_ids"], "an id not on disk is not published")
            (self.d / c.DEDUPE_IDS_JSONL_NAME).rmdir()
            sent = []
            self._restart_poll(c, "export-fault", T, now - 20_000, now, sent, state=exported)
            self.assertEqual(len(sent), 1, "failed write, export, restart: recovered exactly once")
        finally:
            self._restore(c, orig)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(BatchReviewB)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
