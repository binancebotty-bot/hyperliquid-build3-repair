# D4 (Boss, Invariant A): a copy fill skipped at the startup baseline gets an EXACT per-fill proof, written in the same
# atomic state write as the checkpoint, after the journal flush succeeded. Old/ambiguous fills have no proof (stay held).
# Run: python test_d4_baseline_skip_proof.py   (exit 0 pass; no network, no orders, no key)
import os, tempfile, unittest
os.environ.update({"HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(), "HL_LIVE_ENV_FILE": "missing.env", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
                   "HL_LIVE_DISABLE_NETWORK_REFRESH": "1", "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0"})
import HL_Live_Copy_Service_Core as c

HIST = ["d4-hist-%d" % i for i in range(2)]


class HistPoll:
    def poll_copy_account_fills(self, user_wallet, start_ms, end_ms=None, **_k):
        old = c.utc_now_ms() - 7200000
        return ([{"copy_fill_id": fid, "coin": "ETH", "side": "BUY", "price": "1000", "size": "0.01",
                  "timestamp_ms": old + i, "time": old + i, "hash": fid, "oid": str(900000 + i)} for i, fid in enumerate(HIST)],
                "COPY_ACCOUNT_POLLED")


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


class D4BaselineSkipProof(unittest.TestCase):
    def setUp(self):
        _fresh()

    def _baseline(self, hot):
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = HistPoll()
        s = c.CycleSummary()
        core.copy_poll_once(s, hot=hot)
        return core, s

    def test_skipped_fills_get_exact_per_fill_proof_in_the_checkpoint_state_nonhot(self):
        core, s = self._baseline(hot=False)
        self.assertEqual(s.copy_fills_baselined, len(HIST), "setup: both historical fills must be baselined")
        proof = (c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}).get("copy_baseline_skipped_fill_ids")
        self.assertEqual(sorted(proof or []), sorted(HIST), "exact per-fill proof must be in the checkpoint state")

    def test_skipped_fills_get_exact_per_fill_proof_hot_and_survive_restart(self):
        core, s = self._baseline(hot=True)
        self.assertEqual(s.copy_fills_baselined, len(HIST))
        proof = (c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}).get("copy_baseline_skipped_fill_ids")
        self.assertEqual(sorted(proof or []), sorted(HIST))
        restarted = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        restarted.copy_ingestor = HistPoll()
        restarted.copy_poll_once(c.CycleSummary(), hot=False)
        proof2 = (c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}).get("copy_baseline_skipped_fill_ids")
        self.assertEqual(sorted(proof2 or []), sorted(HIST), "a restart must not drop or widen the proof")

    def test_no_proof_for_a_fill_that_was_not_baselined(self):
        _fresh()
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        class Empty:
            def poll_copy_account_fills(self, user_wallet, start_ms, end_ms=None, **_k):
                return [], "COPY_ACCOUNT_POLLED"
        core.copy_ingestor = Empty()
        core.copy_poll_once(c.CycleSummary(), hot=False)
        proof = (c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}).get("copy_baseline_skipped_fill_ids") or []
        self.assertEqual(proof, [], "an empty baseline skips nothing, so it proves nothing")


if __name__ == "__main__":
    unittest.main()
