# D4 (Boss, Invariant A): a copy fill skipped at the startup baseline gets an EXACT per-fill proof, written in the SAME atomic
# write as the final authoritative checkpoint (COPY_POLL_STATE_FILE) that also lists pending custody, only after the journal
# flush succeeded, carried forward on every later poll and across restart. Retained/pending custody ids never get a proof.
# Run: python test_d4_baseline_skip_proof.py   (exit 0 pass; no network, no orders, no key)
import os, tempfile, unittest, unittest.mock
os.environ.update({"HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(), "HL_LIVE_ENV_FILE": "missing.env", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
                   "HL_LIVE_DISABLE_NETWORK_REFRESH": "1", "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0"})
import HL_Live_Copy_Service_Core as c

HIST = ["d4-hist-%d" % i for i in range(2)]
KEY = "copy_baseline_skipped_fill_ids"


def _raw(fid, i):
    old = c.utc_now_ms() - 7200000
    return {"copy_fill_id": fid, "coin": "ETH", "side": "BUY", "price": "1000", "size": "0.01",
            "timestamp_ms": old + i, "time": old + i, "hash": fid, "oid": str(900000 + i)}


class HistPoll:
    def poll_copy_account_fills(self, user_wallet, start_ms, end_ms=None, **_k):
        return [_raw(fid, i) for i, fid in enumerate(HIST)], "COPY_ACCOUNT_POLLED"


class Empty:
    def poll_copy_account_fills(self, user_wallet, start_ms, end_ms=None, **_k):
        return [], "COPY_ACCOUNT_POLLED"


def _fresh():
    for p in (c.COPY_POLL_STATE_FILE, c.CORE_RUNTIME_STATE_FILE, c.SERVICE_STATE_FILE):
        try:
            p.unlink(missing_ok=True)
        except Exception:
            pass
    for p in c.CORE_RUNTIME_STATE_FILE.parent.glob("dedupe*"):  # the journal of processed ids must not leak between tests
        try:
            p.unlink()
        except Exception:
            pass


def _small():
    return c.load_json(c.COPY_POLL_STATE_FILE, {}) or {}


class D4BaselineSkipProof(unittest.TestCase):
    def setUp(self):
        _fresh()

    def _baseline(self, hot):
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = HistPoll()
        s = c.CycleSummary()
        core.copy_poll_once(s, hot=hot)
        return core, s

    def test_proof_is_in_the_final_checkpoint_with_pending_custody_nonhot(self):
        core, s = self._baseline(hot=False)
        self.assertEqual(s.copy_fills_baselined, len(HIST), "setup: both historical fills must be baselined")
        st = _small()
        self.assertEqual(sorted(st.get(KEY) or []), sorted(HIST), "exact proof must be in the final checkpoint file")
        pend = {c.CopyAccountIngestor.copy_fill_id(r) for r in (st.get("pending_copy_fills") or [])}
        self.assertFalse(pend & set(HIST), "a proven-skipped fill must not also be pending custody in the same checkpoint")

    def test_proof_hot_is_carried_forward_and_survives_restart(self):
        core, s = self._baseline(hot=True)
        self.assertEqual(s.copy_fills_baselined, len(HIST))
        self.assertEqual(sorted(_small().get(KEY) or []), sorted(HIST))
        core.copy_ingestor = Empty()
        core.copy_poll_once(c.CycleSummary(), hot=True)  # a later poll rebuilds the checkpoint: the proof must be carried
        self.assertEqual(sorted(_small().get(KEY) or []), sorted(HIST), "the next poll dropped the proof")
        restarted = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        restarted.copy_ingestor = Empty()
        restarted.copy_poll_once(c.CycleSummary(), hot=False)
        self.assertEqual(sorted(_small().get(KEY) or []), sorted(HIST), "a restart must not drop or widen the proof")

    def test_no_proof_for_an_empty_baseline(self):
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = Empty()
        core.copy_poll_once(c.CycleSummary(), hot=False)
        self.assertEqual(_small().get(KEY) or [], [], "an empty baseline skips nothing, so it proves nothing")

    def test_retained_ordinary_custody_id_never_gets_a_skip_proof(self):
        # the reviewer's counterexample: a fill already held in ordinary custody is re-offered below the intent floor
        retained = _raw(HIST[0], 0)
        c.atomic_write_json(c.COPY_POLL_STATE_FILE, {"pending_nonhot_ordinary_fills": [retained]})
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = HistPoll()
        core.copy_poll_once(c.CycleSummary(), hot=False)
        st = _small()
        held = {c.CopyAccountIngestor.copy_fill_id(r) for r in (st.get("pending_nonhot_ordinary_fills") or [])}
        proof = set(st.get(KEY) or [])
        self.assertFalse(held & proof, "an id can not be both held custody and proven skipped: %r vs %r" % (held, proof))
        self.assertNotIn(HIST[0], proof, "the retained id must not be proven skipped")

    def test_held_ordinary_id_is_not_put_into_dedupe_by_the_baseline(self):
        # V2 review: the baseline must only mutate dedupe for the ids it actually admits, never for held custody
        c.atomic_write_json(c.COPY_POLL_STATE_FILE, {"pending_nonhot_ordinary_fills": [_raw(HIST[0], 0)]})
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = HistPoll()
        core.copy_poll_once(c.CycleSummary(), hot=False)
        self.assertNotIn(HIST[0], core.dedupe.processed_copy, "a held id was swallowed into processed_copy by the baseline")
        self.assertIn(HIST[1], core.dedupe.processed_copy, "the admitted id must still be baselined")

    def test_prior_proof_does_not_coexist_with_a_later_hold(self):
        c.atomic_write_json(c.COPY_POLL_STATE_FILE, {KEY: [HIST[0]], "pending_nonhot_ordinary_fills": [_raw(HIST[0], 0)]})
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = Empty()
        core.copy_poll_once(c.CycleSummary(), hot=False)
        self.assertNotIn(HIST[0], _small().get(KEY) or [], "an id now held must lose its earlier proof")

    def test_new_proof_is_written_durably_and_a_reader_returns_it(self):
        seen = []
        real = c.atomic_write_json
        def spy(path, payload, *a, **k):
            if path == c.COPY_POLL_STATE_FILE and isinstance(payload, dict) and payload.get(KEY):
                seen.append(bool(k.get("durable")))
            return real(path, payload, *a, **k)
        with unittest.mock.patch.object(c, "atomic_write_json", spy):
            self._baseline(hot=False)
        self.assertTrue(seen and all(seen), "the write that publishes a new proof must be durable (fsync): %r" % seen)
        self.assertEqual(c.baseline_skip_proof_ids(), set(HIST))

    def test_failed_final_replace_leaves_no_proof_and_reopen_makes_no_false_proof(self):
        real = c.os.replace
        state = {"n": 0}
        def flaky(src, dst, *a, **k):
            if str(dst).endswith(c.COPY_POLL_STATE_FILE.name) and ".tmp" in str(src):
                state["n"] += 1
                if state["n"] == 2:  # the FINAL checkpoint replace (the first is the pre-baseline custody write)
                    raise OSError("simulated final replace failure")  # PermissionError would be retried by the writer
            return real(src, dst, *a, **k)
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = HistPoll()
        with unittest.mock.patch.object(c.os, "replace", flaky):
            try:
                core.copy_poll_once(c.CycleSummary(), hot=False)
            except Exception:
                pass
        self.assertEqual(c.baseline_skip_proof_ids(), set(), "a failed final checkpoint replace must leave no visible proof")
        restarted = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        restarted.copy_ingestor = Empty()
        restarted.copy_poll_once(c.CycleSummary(), hot=False)
        self.assertTrue(c.baseline_skip_proof_ids() <= set(HIST), "reopen may only certify ids of the write-ahead intent")
        self.assertTrue(set(HIST) <= restarted.dedupe.processed_copy or c.baseline_skip_proof_ids() == set(),
                        "a proof after reopen requires the journal to hold the ids")

    def test_reader_rejects_incomplete_conflicting_or_malformed_receipts(self):
        W = c.COPY_POLL_STATE_FILE
        ok = {"copy_baseline_receipt_v": 1, "pending_copy_fills": [], "pending_cutover_fill_ids": [], "pending_nonhot_ordinary_fills": []}
        c.atomic_write_json(W, dict(ok, **{KEY: ["A", "B"]}))
        self.assertEqual(c.baseline_skip_proof_ids(), {"A", "B"}, "a complete well-formed generation certifies")
        c.atomic_write_json(W, {KEY: ["A"]})
        self.assertEqual(c.baseline_skip_proof_ids(), set(), "a bare receipt without the completed-generation shape proves nothing")
        c.atomic_write_json(W, dict(ok, cutover_baseline_incomplete=True, **{KEY: ["A"]}))
        self.assertEqual(c.baseline_skip_proof_ids(), set(), "an incomplete baseline generation proves nothing")
        c.atomic_write_json(W, dict(ok, **{KEY: ["A", "B"], "pending_cutover_fill_ids": ["A"]}))
        self.assertEqual(c.baseline_skip_proof_ids(), {"B"}, "an id in pending custody is not proven")
        c.atomic_write_json(W, dict(ok, **{KEY: ["A", "B"], "pending_copy_fills": [{"copy_fill_id": "B"}]}))
        self.assertEqual(c.baseline_skip_proof_ids(), {"A"})
        c.atomic_write_json(W, dict(ok, **{KEY: ["A", "B"], "pending_nonhot_ordinary_fills": [{"copy_fill_id": "A"}]}))
        self.assertEqual(c.baseline_skip_proof_ids(), {"B"})
        for bad in ("ABC", 7, {"A": 1}, None, [1, None, ""]):
            c.atomic_write_json(W, dict(ok, **{KEY: bad}))
            self.assertEqual(c.baseline_skip_proof_ids() - {"A", "B"}, set(), "malformed receipt %r" % (bad,))
            self.assertEqual(c.baseline_skip_proof_ids() if not isinstance(bad, list) else set(), set(), "malformed receipt %r must not certify" % (bad,))
        for key, badc in (("pending_cutover_fill_ids", "A"), ("pending_copy_fills", {"copy_fill_id": "A"}),
                          ("pending_nonhot_ordinary_fills", "A"), ("pending_copy_fills", None)):
            c.atomic_write_json(W, dict(ok, **{KEY: ["A"], key: badc}))
            self.assertEqual(c.baseline_skip_proof_ids(), set(), "malformed/missing custody container %s=%r must fail closed" % (key, badc))
        bad2 = dict(ok, **{KEY: ["A"]}); del bad2["pending_nonhot_ordinary_fills"]
        c.atomic_write_json(W, bad2)
        self.assertEqual(c.baseline_skip_proof_ids(), set(), "a missing custody container must fail closed")

    def test_proof_covers_only_newly_added_ids_not_already_known_ones(self):
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.dedupe.accept_copy(HIST[1])  # already known to dedupe before the baseline
        core.copy_ingestor = HistPoll()
        core.copy_poll_once(c.CycleSummary(), hot=False)
        self.assertNotIn(HIST[1], _small().get(KEY) or [], "an already-known id was not newly baselined; no proof for it")

    def test_failed_final_write_keeps_raw_unresolved_custody_on_disk(self):
        real = c.os.replace
        n = {"n": 0}
        def flaky(src, dst, *a, **k):
            if str(dst).endswith(c.COPY_POLL_STATE_FILE.name) and ".tmp" in str(src):
                n["n"] += 1
                if n["n"] == 2:
                    raise OSError("simulated final replace failure")
            return real(src, dst, *a, **k)
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = HistPoll()
        with unittest.mock.patch.object(c.os, "replace", flaky):
            try:
                core.copy_poll_once(c.CycleSummary(), hot=False)
            except Exception:
                pass
        st = _small()
        raw = {c.CopyAccountIngestor.copy_fill_id(r) for r in (st.get("pending_copy_fills") or [])}
        self.assertTrue(set(HIST) <= raw, "the raw unresolved custody for the skipped fills must still be on disk: %r" % raw)
        self.assertTrue(st.get("cutover_baseline_incomplete"), "the generation must still be marked incomplete")

    def _crash_final_write(self, core):
        real = c.os.replace
        n = {"n": 0, "fired": 0}
        def flaky(src, dst, *a, **k):
            if str(dst).endswith(c.COPY_POLL_STATE_FILE.name) and ".tmp" in str(src):
                n["n"] += 1
                if n["n"] == 2:
                    n["fired"] += 1
                    raise OSError("simulated final replace failure")
            return real(src, dst, *a, **k)
        with unittest.mock.patch.object(c.os, "replace", flaky):
            try:
                core.copy_poll_once(c.CycleSummary(), hot=False)
            except Exception:
                pass
        return n["fired"]

    def test_crash_after_journal_flush_is_resumed_with_a_validated_proof_never_silently_dropped(self):
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = HistPoll()
        self.assertEqual(self._crash_final_write(core), 1, "the intended final replace fault must have fired")
        restarted = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        self.assertTrue(set(HIST) <= restarted.dedupe.processed_copy, "the recovered journal must include the ids")
        restarted.copy_ingestor = Empty()
        restarted.copy_poll_once(c.CycleSummary(), hot=False)
        st = _small()
        raw = {c.CopyAccountIngestor.copy_fill_id(r) for r in (st.get("pending_copy_fills") or [])}
        for fid in HIST:
            self.assertTrue(fid in c.baseline_skip_proof_ids() or fid in raw,
                            "%s is neither proven skipped nor held after the resumed poll" % fid)
        again = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        again.copy_ingestor = Empty()
        again.copy_poll_once(c.CycleSummary(), hot=False)
        raw2 = {c.CopyAccountIngestor.copy_fill_id(r) for r in (_small().get("pending_copy_fills") or [])}
        for fid in HIST:
            self.assertTrue(fid in c.baseline_skip_proof_ids() or fid in raw2, "%s lost after a second reopen" % fid)

    def test_crash_before_journal_flush_promotes_nothing(self):
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = HistPoll()
        with unittest.mock.patch.object(core.dedupe, "flush_jsonl", return_value=False):
            core.copy_poll_once(c.CycleSummary(), hot=False)
        restarted = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        restarted.copy_ingestor = Empty()
        restarted.copy_poll_once(c.CycleSummary(), hot=False)
        for fid in HIST:
            if fid not in restarted.dedupe.processed_copy:
                self.assertNotIn(fid, c.baseline_skip_proof_ids(), "an intent whose journal write never happened must not become a proof")

    def test_two_faults_during_recovery_never_leave_an_id_neither_proven_nor_held(self):
        real = c.os.replace
        st = {"phase": 1, "n": 0, "fired": 0}
        def flaky(src, dst, *a, **k):
            if str(dst).endswith(c.COPY_POLL_STATE_FILE.name) and ".tmp" in str(src):
                st["n"] += 1
                if (st["phase"] == 1 and st["n"] == 2) or st["phase"] == 2:  # poll 1: the final replace; poll 2: EVERY replace
                    st["fired"] += 1
                    raise OSError("simulated replace failure")
            return real(src, dst, *a, **k)
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = HistPoll()
        with unittest.mock.patch.object(c.os, "replace", flaky):
            try:
                core.copy_poll_once(c.CycleSummary(), hot=False)
            except Exception:
                pass
            self.assertEqual(st["fired"], 1, "fault 1 must have fired")
            st["phase"] = 2
            core.copy_ingestor = Empty()
            try:
                core.copy_poll_once(c.CycleSummary(), hot=False)
            except Exception:
                pass
        for _ in range(2):  # reopen twice with healthy writes
            again = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
            again.copy_ingestor = Empty()
            again.copy_poll_once(c.CycleSummary(), hot=False)
            raw = {c.CopyAccountIngestor.copy_fill_id(r) for r in (_small().get("pending_copy_fills") or [])}
            for fid in HIST:
                self.assertTrue(fid in c.baseline_skip_proof_ids() or fid in raw, "%s is neither proven nor held after two faults" % fid)

    def test_an_unversioned_prior_receipt_is_never_restamped_by_a_clean_poll(self):
        c.atomic_write_json(c.COPY_POLL_STATE_FILE, {KEY: ["A"], "pending_copy_fills": [], "pending_cutover_fill_ids": [],
                                                     "pending_nonhot_ordinary_fills": []})  # old/unversioned list
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = Empty()
        core.copy_poll_once(c.CycleSummary(), hot=False)
        self.assertNotIn("A", c.baseline_skip_proof_ids(), "an unversioned old list must not be certified by re-stamping")

    def test_two_faults_crash_between_flush_and_runtime_state_then_failed_recovery_writes(self):
        real = c.os.replace
        st = {"phase": 1, "fired1": 0, "fired2": 0}
        def flaky(src, dst, *a, **k):
            d = str(dst)
            if ".tmp" in str(src):
                if st["phase"] == 1 and d.endswith(c.CORE_RUNTIME_STATE_FILE.name):  # the runtime-state write right after the flush
                    st["fired1"] += 1
                    raise OSError("simulated runtime-state replace failure")
                if st["phase"] == 2 and d.endswith(c.COPY_POLL_STATE_FILE.name):  # recovery: every checkpoint write fails
                    st["fired2"] += 1
                    raise OSError("simulated recovery replace failure")
            return real(src, dst, *a, **k)
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = HistPoll()
        with unittest.mock.patch.object(c.os, "replace", flaky):
            try:
                core.copy_poll_once(c.CycleSummary(), hot=False)
            except Exception:
                pass
        self.assertGreaterEqual(st["fired1"], 1, "fault 1 must have fired")
        with unittest.mock.patch.object(c.os, "replace", flaky):
            st["phase"] = 2
            r = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
            r.copy_ingestor = HistPoll()  # the exchange re-offers the same historical fills
            try:
                r.copy_poll_once(c.CycleSummary(), hot=False)
            except Exception:
                pass
        self.assertGreaterEqual(st["fired2"], 1, "fault 2 must have fired")
        for _ in range(2):
            again = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
            again.copy_ingestor = HistPoll()
            again.copy_poll_once(c.CycleSummary(), hot=False)
            sm = _small()
            raw = {c.CopyAccountIngestor.copy_fill_id(r) for r in (sm.get("pending_copy_fills") or []) + (sm.get("pending_nonhot_ordinary_fills") or [])}
            for fid in HIST:
                self.assertTrue(fid in c.baseline_skip_proof_ids() or fid in raw or fid not in again.dedupe.processed_copy,
                                "%s is processed but neither proven nor held after two faults" % fid)

    def test_visible_journal_bytes_after_fd_fsync_eio_do_not_become_a_proof(self):
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = HistPoll()
        fired = {"n": 0}
        real_flush = core.dedupe.flush_jsonl
        def visible_then_eio():
            real_flush()  # complete bytes become visible in the journal ...
            fired["n"] += 1
            return False  # ... but the fd fsync failed (EIO): the baseline is NOT committed
        with unittest.mock.patch.object(core.dedupe, "flush_jsonl", visible_then_eio):
            core.copy_poll_once(c.CycleSummary(), hot=False)
        self.assertGreaterEqual(fired["n"], 1, "the fd fsync fault must have fired")
        probe = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        self.assertTrue(set(HIST) <= probe.dedupe.processed_copy, "precondition: the visible bytes are loaded as membership on reopen")
        for _ in range(2):
            again = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
            again.copy_ingestor = Empty()
            again.copy_poll_once(c.CycleSummary(), hot=False)
            sm = _small()
            held = {c.CopyAccountIngestor.copy_fill_id(r) for r in (sm.get("pending_copy_fills") or []) + (sm.get("pending_nonhot_ordinary_fills") or [])}
            for fid in HIST:
                self.assertIn(fid, held, "%s must stay held: recovered membership is not a verified baseline commit" % fid)
                self.assertNotIn(fid, c.baseline_skip_proof_ids())

    def test_legacy_incomplete_raw_without_intent_survives_the_final_replace(self):
        rows = [{"copy_fill_id": h, "time": 1} for h in HIST]
        c.atomic_write_json(c.COPY_POLL_STATE_FILE, {"cutover_baseline_incomplete": True, "pending_copy_fills": rows, "pending_cutover_fill_ids": []})
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        for h in HIST:
            core.dedupe.processed_copy.add(h)
        core.copy_ingestor = Empty()
        core.copy_poll_once(c.CycleSummary(), hot=False)
        sm = _small()
        held = {c.CopyAccountIngestor.copy_fill_id(r) for r in (sm.get("pending_copy_fills") or [])}
        for fid in HIST:
            self.assertTrue(fid in held and fid not in c.baseline_skip_proof_ids(), "%s: raw dropped without a receipt" % fid)

    def _held_ids(self):
        sm = _small()
        return {c.CopyAccountIngestor.copy_fill_id(r) for r in (sm.get("pending_copy_fills") or []) + (sm.get("pending_nonhot_ordinary_fills") or [])}

    def test_page_cap_then_complete_reopen_keeps_the_raw_held(self):
        class Partial:
            def poll_copy_account_fills(self, user_wallet, start_ms, end_ms=None, **_k):
                return [_raw(fid, i) for i, fid in enumerate(HIST)], "COPY_ACCOUNT_POLL_PARTIAL"
        rows = [_raw(h, i) for i, h in enumerate(HIST)]
        c.atomic_write_json(c.COPY_POLL_STATE_FILE, {"cutover_baseline_incomplete": True, "pending_copy_fills": rows,
                                                     "pending_cutover_fill_ids": [], "copy_baseline_skip_intent_ids": list(HIST)})
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        for h in HIST:
            core.dedupe.processed_copy.add(h)
        core.copy_ingestor = Partial()
        core.copy_poll_once(c.CycleSummary(), hot=False)
        for _ in range(2):
            again = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
            for h in HIST:
                again.dedupe.processed_copy.add(h)
            again.copy_ingestor = Empty()
            again.copy_poll_once(c.CycleSummary(), hot=False)
            for fid in HIST:
                self.assertIn(fid, self._held_ids(), "%s dropped after page cap then a complete poll" % fid)
                self.assertNotIn(fid, c.baseline_skip_proof_ids())

    def test_before_first_journal_crash_neither_certifies_nor_replays_automatically(self):
        rows = [_raw(h, i) for i, h in enumerate(HIST)]
        c.atomic_write_json(c.COPY_POLL_STATE_FILE, {"cutover_baseline_incomplete": True, "pending_copy_fills": rows,
                                                     "pending_cutover_fill_ids": [], "copy_baseline_skip_intent_ids": list(HIST)})
        for _ in range(2):
            again = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
            self.assertFalse(set(HIST) & again.dedupe.processed_copy, "precondition: the journal never saw the ids")
            again.copy_ingestor = Empty()
            again.copy_poll_once(c.CycleSummary(), hot=False)
            for fid in HIST:
                self.assertNotIn(fid, c.baseline_skip_proof_ids(), "%s certified without a committed baseline" % fid)
                self.assertIn(fid, self._held_ids(), "%s lost" % fid)
            self.assertFalse(set(HIST) & again.dedupe.processed_copy, "held raws must not be silently re-baselined or replayed")

    def test_held_raw_never_reaches_any_matcher_even_with_exact_owner_evidence_while_ordinary_control_does(self):
        held = _raw("d4-held-0", 0)
        ctrl = _raw("d4-ctrl-0", 1)
        c.atomic_write_json(c.COPY_POLL_STATE_FILE, {"pending_copy_fills": [dict(held, _baseline_unproven=True)], "pending_cutover_fill_ids": [],
                                                     "pending_nonhot_ordinary_fills": [], "last_copy_poll_ms": c.utc_now_ms() - 60000})
        class Offer:
            def poll_copy_account_fills(self_, user_wallet, start_ms, end_ms=None, **_k):
                return [dict(held), dict(ctrl, timestamp_ms=c.utc_now_ms() - 1000, time=c.utc_now_ms() - 1000)], "COPY_ACCOUNT_POLLED"
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.dedupe.copy_account_baseline_set = True
        core.copy_ingestor = Offer()
        seen = []
        def rec_a(raw, *a, **k):
            seen.append(c.CopyAccountIngestor.copy_fill_id(raw)); return True
        def rec_b(raw, owner, oid, *a, **k):
            seen.append(c.CopyAccountIngestor.copy_fill_id(raw)); return True
        with unittest.mock.patch.object(core.matcher, "match_and_apply", rec_a), \
             unittest.mock.patch.object(core.matcher, "match_cutover_and_apply", rec_b), \
             unittest.mock.patch.object(core, "_cutover_send_owner", lambda raw, rows: {"owner": "synthetic-exact"}):
            for hot in (False, True, False):
                core.copy_poll_once(c.CycleSummary(), hot=hot)
        self.assertNotIn("d4-held-0", seen, "the held raw reached a booking path with exact owner evidence: %r" % seen)
        self.assertIn("d4-ctrl-0", seen, "positive control: an ordinary fill with the same evidence must still be booked")

    def _held_lane(self, hot_first, offer_empty, drop_oid):
        held = _raw("d4-held-0", 0)
        now = c.utc_now_ms()
        ctrl = dict(_raw("d4-ctrl-0", 1), timestamp_ms=now - 1000, time=now - 1000)
        if drop_oid:
            held.pop("oid", None); ctrl.pop("oid", None)
        c.atomic_write_json(c.COPY_POLL_STATE_FILE, {"pending_copy_fills": [dict(held, _baseline_unproven=True)] + ([] if offer_empty else [ctrl]),
                                                     "pending_cutover_fill_ids": [], "pending_nonhot_ordinary_fills": [],
                                                     "last_copy_poll_ms": now - 60000})
        class Offer:
            def poll_copy_account_fills(self_, user_wallet, start_ms, end_ms=None, **_k):
                return ([] if offer_empty else [dict(ctrl)]), "COPY_ACCOUNT_POLLED"
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.dedupe.copy_account_baseline_set = True
        core.copy_ingestor = Offer()
        seen = []
        def rec_a(raw, *a, **k):
            seen.append(c.CopyAccountIngestor.copy_fill_id(raw)); return True
        def rec_b(raw, owner, oid, *a, **k):
            seen.append(c.CopyAccountIngestor.copy_fill_id(raw)); return True
        with unittest.mock.patch.object(core.matcher, "match_and_apply", rec_a), \
             unittest.mock.patch.object(core.matcher, "match_cutover_and_apply", rec_b), \
             unittest.mock.patch.object(core, "_cutover_send_owner", lambda raw, rows: {"owner": "synthetic-exact"}):
            for hot in ((True, False) if hot_first else (False, True)):
                core.copy_poll_once(c.CycleSummary(), hot=hot)
        self.assertNotIn("d4-held-0", seen, "held raw booked: %r" % seen)
        self.assertIn("d4-held-0", self._held_ids(), "held raw custody lost")
        return seen

    def test_hot_first_fresh_core_with_empty_exchange_never_books_the_retained_held_seed(self):
        self._held_lane(hot_first=True, offer_empty=True, drop_oid=False)

    def test_hot_first_with_an_ordinary_control_books_only_the_control(self):
        seen = self._held_lane(hot_first=True, offer_empty=False, drop_oid=False)
        self.assertIn("d4-ctrl-0", seen, "positive control missing")

    def test_nonhot_fallback_without_a_positive_oid_never_books_the_held_seed(self):
        self._held_lane(hot_first=False, offer_empty=True, drop_oid=True)

    def test_nonhot_no_oid_lane_with_ordinary_control(self):
        seen = self._held_lane(hot_first=False, offer_empty=False, drop_oid=True)
        self.assertIn("d4-ctrl-0", seen, "positive control missing in the no-OID lane")


if __name__ == "__main__":
    unittest.main()
