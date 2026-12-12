# D4 (Boss, Invariant A): a copy fill skipped at the startup baseline gets an EXACT per-fill proof, written in the SAME atomic
# write as the final authoritative checkpoint (COPY_POLL_STATE_FILE) that also lists pending custody, only after the journal
# flush succeeded, carried forward on every later poll and across restart. Retained/pending custody ids never get a proof.
# Run: python test_d4_baseline_skip_proof.py   (exit 0 pass; no network, no orders, no key)
import os, tempfile, unittest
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


if __name__ == "__main__":
    unittest.main()
