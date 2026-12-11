import os, threading, tempfile, unittest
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
    """Audit writer shaped like AuditLogWriter.append_reconciliation: real CSV rows on disk."""
    def write(event, status, **kwargs):
        row = {k: "" for k in c.RECONCILIATION_FIELDS}
        row.update({"created_at": c.utc_now_iso(), "created_at_ms": c.utc_now_ms(), "event": event, "status": status})
        row.update({k: ("" if v is None else str(v)) for k, v in kwargs.items() if k in c.RECONCILIATION_FIELDS})
        c.append_csv(sink_path, c.RECONCILIATION_FIELDS, row)
    return write


class Round2(unittest.TestCase):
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

    def _restart_poll(self, c, fid, T, cursor, now, sent):
        fill = c.LeaderFill(fid, W, "BTC", "BUY", 100.0, 6.0, T, "TEST", 0, {"startPosition": "4", "dir": "Open Long"})
        restarted = _ready(R.make_core(self.d, sent))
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
        return restarted, fill

    # 1. ambiguity gate: a fill held as ambiguous is refused by every entry point, not only by the restart poll
    def test_1_ambiguous_fill_is_gated_against_reoffer(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            now = c.utc_now_ms(); T = now - 60_000
            self._intent(c, "gated", T, T + 2000)              # no attempt history file: ambiguity hold
            sent = []
            restarted, fill = self._restart_poll(c, "gated", T, now - 20_000, now, sent)
            restarted._process_leader_fill_inner(fill, None, "")  # a normal poll or WebSocket offers it again
            self.assertEqual(sent, [], "an ambiguity hold gates the id: no entry point can send it")
        finally:
            self._restore(c, orig)

    # 2a. a blank status is not a disposition
    def test_2a_blank_terminal_status_is_not_final(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            now = c.utc_now_ms(); T = now - 60_000
            self._intent(c, "blank-status", T, T + 2000)
            c.SEND_ATTEMPTS_CSV.touch()
            self._terminal(c, "blank-status", "")
            sent = []
            self._restart_poll(c, "blank-status", T, now - 20_000, now, sent)
            self.assertEqual(len(sent), 1, "a blank status is not a positive disposition: recoverable")
        finally:
            self._restore(c, orig)

    # 2b. the audit fallback row is not a disposition
    def test_2b_no_terminal_recorded_row_is_not_final(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            now = c.utc_now_ms(); T = now - 60_000
            self._intent(c, "no-terminal", T, T + 2000)
            c.SEND_ATTEMPTS_CSV.touch()
            self._terminal(c, "no-terminal", "BLOCKED_NO_TERMINAL_RECORDED")
            sent = []
            self._restart_poll(c, "no-terminal", T, now - 20_000, now, sent)
            self.assertEqual(len(sent), 1, "BLOCKED_NO_TERMINAL_RECORDED records no disposition: recoverable")
        finally:
            self._restore(c, orig)

    # 2c. a torn last row is incomplete history
    def test_2c_torn_attempt_row_is_a_hold(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            now = c.utc_now_ms(); T = now - 60_000
            self._intent(c, "torn", T, T + 2000)
            header = ",".join(c.SEND_ATTEMPT_FIELDS)
            c.SEND_ATTEMPTS_CSV.write_text(header + "\n" + "att-1,torn", encoding="utf-8")  # no newline, short row
            sent = []
            self._restart_poll(c, "torn", T, now - 20_000, now, sent)
            self.assertEqual(sent, [], "a torn or short attempt row is incomplete history: hold")
        finally:
            self._restore(c, orig)

    # 2d. a gap in the rotated history is possibly pruned history
    def test_2d_rotation_gap_is_a_hold(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            now = c.utc_now_ms(); T = now - 3 * 3600_000
            self._intent(c, "gapped", T, T + 2000)
            header = ",".join(c.SEND_ATTEMPT_FIELDS) + "\n"
            for n in (1, 3):  # copy 2 is missing
                (self.d / f"{c.SEND_ATTEMPTS_CSV.stem}.20261211.{n}.csv").write_text(header, encoding="utf-8")
            c.SEND_ATTEMPTS_CSV.write_text(header, encoding="utf-8")
            sent = []
            self._restart_poll(c, "gapped", T, now - 2 * 3600_000 - 20_000, now, sent)
            self.assertEqual(sent, [], "a gap in the rotated history may hide an attempt: hold")
        finally:
            self._restore(c, orig)

    # 3. a held entry is kept when its terminal write fails
    def test_3_held_entry_kept_when_terminal_write_fails(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        try:
            T = c.utc_now_ms() - 60_000
            fill = c.LeaderFill("held-entry", W, "BTC", "BUY", 100.0, 6.0, T, "TEST", 0,
                                {"startPosition": "4", "dir": "Open Long"})
            sent = []
            core = _ready(R.make_core(self.d, sent))
            core._send_attempts_path = self.d / "send_attempts.csv"
            core._send_attempts_path.touch()
            intent = core.intent_builder.build(fill)
            core.sender.send_if_allowed = lambda i, _r: (False, "BLOCKED_TEST")   # refused, no order
            def broken(*_a, **_k): raise OSError(28, "No space left on device")
            core._append_send_terminal = broken
            core._held_entries = {intent.intent_id: (fill, intent, "held for test")}
            core._retry_held_entries()
            self.assertIn(intent.intent_id, core._held_entries, "no terminal record on disk: the held entry is kept")
        finally:
            self._restore(c, orig)

    # 4. failed fsync, export, restart: the decision is final via its positive terminal row, so nothing is sent twice
    def test_4_failed_fsync_export_restart_never_sends_twice(self):
        import HL_Live_Copy_Service_Core as c
        orig = self._paths(c)
        real_fsync = os.fsync
        try:
            now = c.utc_now_ms(); T = now - 60_000
            fill = c.LeaderFill("fsync-decided", W, "BTC", "BUY", 100.0, 6.0, T, "TEST", 0,
                                {"startPosition": "4", "dir": "Open Long"})
            self._intent(c, "fsync-decided", T, T + 2000)
            c.SEND_ATTEMPTS_CSV.touch()
            sent0 = []
            core = _ready(R.make_core(self.d, sent0))
            write_row = _recon_writer(c, c.RECONCILIATION_CSV)
            # INVARIANT: a positive disposition row carries an allowlisted status, the only kind that is final
            core._append_send_terminal = lambda f, i, status: write_row(
                "SEND_TERMINAL", "MISSED_ENTRY_LEADER_ALREADY_CLOSED", leader_fill_id=f.leader_fill_id,
                leader_wallet=f.leader_wallet, intent_id=i.intent_id)
            def failing_fsync(_fd):
                raise OSError(5, "I/O error on fsync")
            os.fsync = failing_fsync  # the JSONL decision write is not durable
            try:
                core._process_leader_fill_inner(fill, None, "")  # BLOCKED: the positive decision row is on disk
            finally:
                os.fsync = real_fsync
            self.assertEqual(len(sent0), 1, "the fill was decided once in this process")
            self.assertLessEqual(core.leader_cursor_next(W, T + 60_000), T, "the pin holds: the write is not durable")
            exported = core.dedupe.export()
            self.assertNotIn("fsync-decided", exported["processed_leader_fill_ids"], "not published before the write")
            sent = []
            restarted, fill2 = self._restart_poll(c, "fsync-decided", T, now - 20_000, now, sent)
            restarted._process_leader_fill_inner(fill2, None, "")  # a re-offer after restart
            self.assertEqual(sent, [], "a positive terminal row on disk is final: never sent twice")
        finally:
            os.fsync = real_fsync
            self._restore(c, orig)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Round2)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
