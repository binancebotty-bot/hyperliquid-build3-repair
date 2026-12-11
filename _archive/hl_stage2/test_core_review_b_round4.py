# INVARIANT: P0-2 review batch 2 (Reviewer B, coordinator 15:00Z). Testnet fixtures only; no wire, no keys, no mainnet.
import json, os, threading, unittest, tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
import HL_Live_Copy_Service_Core as c
import test_core_crash_recovery_real_dedupe as R
from test_core_proportional_reduction import W


def _ready(core):
    core._pending_ts = {}
    core._queued_lock = threading.Lock()
    core._deferred = {}
    core._deferred_lock = threading.Lock()
    return core


def _recon_writer(sink_path):
    def write(event, status, **kwargs):
        row = {k: "" for k in c.RECONCILIATION_FIELDS}
        row.update({"created_at": c.utc_now_iso(), "created_at_ms": c.utc_now_ms(), "event": event, "status": status})
        row.update({k: ("" if v is None else str(v)) for k, v in kwargs.items() if k in c.RECONCILIATION_FIELDS})
        c.append_csv(sink_path, c.RECONCILIATION_FIELDS, row)
    return write


class Round4(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self._orig = {n: getattr(c, n) for n in ("ORDER_INTENTS_CSV", "SEND_ATTEMPTS_CSV", "RECONCILIATION_CSV")}
        for n in self._orig:
            setattr(c, n, self.d / (n.lower() + ".csv"))
        self._orig_history = c.audit_history_paths

    def tearDown(self):
        for n, v in self._orig.items():
            setattr(c, n, v)
        c.audit_history_paths = self._orig_history

    def _intent(self, fid, T, created):
        irow = {k: "" for k in c.ORDER_INTENT_FIELDS}
        irow.update({"intent_id": "i-" + fid, "leader_fill_id": fid, "leader_wallet": W, "coin": "BTC",
                     "created_at_ms": str(created), "notes": f"lifecycle=ADD;leader_fill_ts_ms={T}"})
        c.append_csv(c.ORDER_INTENTS_CSV, c.ORDER_INTENT_FIELDS, irow)

    def _terminal(self, fid, status):
        c.append_csv(c.RECONCILIATION_CSV, c.RECONCILIATION_FIELDS,
                     {**{k: "" for k in c.RECONCILIATION_FIELDS}, "event": "SEND_TERMINAL", "status": status,
                      "leader_fill_id": fid, "leader_wallet": W})

    def _restart_poll(self, fid, T, cursor, now, sent):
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

    # 1. the ambiguity gate reaches held entries: a held entry for an ambiguous fill is never sent
    def test_1_held_entry_for_ambiguous_fill_is_not_sent(self):
        now = c.utc_now_ms(); T = now - 60_000
        fill = c.LeaderFill("held-amb", W, "BTC", "BUY", 100.0, 6.0, T, "TEST", 0, {"startPosition": "4", "dir": "Open Long"})
        sent = []
        core = _ready(R.make_core(self.d, sent))
        core._send_attempts_path = c.SEND_ATTEMPTS_CSV
        intent = core.intent_builder.build(fill)
        core._ambiguous_fills = {"held-amb"}
        core._held_entries = {intent.intent_id: (fill, intent, "held for test")}
        core._retry_held_entries()
        self.assertEqual(sent, [], "an ambiguity-held fill is never sent from the held-entry retry")
        self.assertIn(intent.intent_id, core._held_entries)

    # 2a. the attempt header must be exactly the expected header
    def test_2a_wrong_header_is_a_hold(self):
        now = c.utc_now_ms(); T = now - 60_000
        self._intent("wrong-header", T, T + 2000)
        c.SEND_ATTEMPTS_CSV.write_text("fill,side\nx,BUY\n", encoding="utf-8")
        sent = []
        self._restart_poll("wrong-header", T, now - 20_000, now, sent)
        self.assertEqual(sent, [], "a foreign header is not the attempt history: hold")

    # 2b. a missing calendar day between rotated copies is a hold
    def test_2b_missing_day_is_a_hold(self):
        now = c.utc_now_ms(); T = now - 60_000
        self._intent("missing-day", T, T + 2000)
        header = ",".join(c.SEND_ATTEMPT_FIELDS) + "\n"
        today = datetime.now(timezone.utc).date()
        for offset in (2, 0):  # the day in between has no copy
            day = (today - timedelta(days=offset)).strftime("%Y%m%d")
            (self.d / f"{c.SEND_ATTEMPTS_CSV.stem}.{day}.1.csv").write_text(header, encoding="utf-8")
        c.SEND_ATTEMPTS_CSV.write_text(header, encoding="utf-8")
        sent = []
        self._restart_poll("missing-day", T, now - 20_000, now, sent)
        self.assertEqual(sent, [], "a missing day in the rotated history may hide attempts: hold")

    # 3. a listed attempt copy that vanishes under the read is a hold, not a silent skip
    def test_3_vanished_copy_is_a_hold(self):
        now = c.utc_now_ms(); T = now - 60_000
        self._intent("vanished", T, T + 2000)
        c.SEND_ATTEMPTS_CSV.touch()
        real = self._orig_history
        c.audit_history_paths = lambda p: real(p) + [self.d / "vanished-copy.csv"]
        sent = []
        self._restart_poll("vanished", T, now - 20_000, now, sent)
        self.assertEqual(sent, [], "a listed copy that vanished leaves its rows unknown: hold")

    # 4a. an allowlisted positive status is final
    def test_4a_allowlisted_status_is_final(self):
        now = c.utc_now_ms(); T = now - 60_000
        self._intent("final-status", T, T + 2000)
        c.SEND_ATTEMPTS_CSV.touch()
        self._terminal("final-status", "MISSED_ENTRY_LEADER_ALREADY_CLOSED")
        sent = []
        self._restart_poll("final-status", T, now - 20_000, now, sent)
        self.assertEqual(sent, [], "an allowlisted positive disposition is final: no resend")

    # 4b. a status outside the allowlist is not a disposition
    def test_4b_unlisted_status_is_not_final(self):
        now = c.utc_now_ms(); T = now - 60_000
        self._intent("unlisted-status", T, T + 2000)
        c.SEND_ATTEMPTS_CSV.touch()
        self._terminal("unlisted-status", "SOME_NEW_OUTCOME_LABEL")  # no not-final token: only the allowlist can refuse it
        sent = []
        self._restart_poll("unlisted-status", T, now - 20_000, now, sent)
        self.assertEqual(len(sent), 1, "a status not on the allowlist is recoverable: exactly one send")

    # 5. isolated fsync fault: the write is rolled back, nothing masks it, a real restart recovers exactly once
    def test_5_fsync_fault_isolated_then_real_restart_recovers_once(self):
        now = c.utc_now_ms(); T = now - 60_000
        fill = c.LeaderFill("fsync-iso", W, "BTC", "BUY", 100.0, 6.0, T, "TEST", 0, {"startPosition": "4", "dir": "Open Long"})
        self._intent("fsync-iso", T, T + 2000)
        c.SEND_ATTEMPTS_CSV.touch()
        sent0 = []
        core = _ready(R.make_core(self.d, sent0))
        core._append_send_terminal = lambda *a: None  # no positive row: the decision is in memory only
        real_fsync = os.fsync

        def failing_fsync(_fd):
            raise OSError(5, "I/O error on fsync")
        os.fsync = failing_fsync  # the fault is the fsync alone: the write itself succeeds before it
        try:
            core._process_leader_fill_inner(fill, None, "")
        finally:
            os.fsync = real_fsync
        jsonl = self.d / c.DEDUPE_IDS_JSONL_NAME
        self.assertTrue(not jsonl.exists() or "fsync-iso" not in jsonl.read_text(encoding="utf-8"),
                        "the unfsynced bytes are rolled back: they cannot mask the decision")
        exported = core.dedupe.export()
        self.assertNotIn("fsync-iso", exported["processed_leader_fill_ids"], "unpublished until durable")
        (self.d / "export.json").write_text(json.dumps(exported), encoding="utf-8")  # the exported state, on disk
        sent = []
        restarted, fill2 = self._restart_poll("fsync-iso", T, now - 20_000, now, sent)
        restarted._process_leader_fill_inner(fill2, None, "")  # a re-offer after the real restart
        self.assertEqual(len(sent), 1, "no durable evidence and no attempt: recovered exactly once")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Round4)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
