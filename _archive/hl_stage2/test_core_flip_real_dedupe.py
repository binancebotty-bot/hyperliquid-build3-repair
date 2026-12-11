import os, tempfile, unittest
os.environ.update({"HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(), "HL_LIVE_ENV_FILE": "missing.env", "HL_LIVE_SCOPE_SWEEP_THREAD": "0"})
import json as _json, time as _time  # a live cycle always has a fresh validated follower stamp; seed one (fail-closed gate)
with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "exchange_account_snapshot.json"), "w") as _f:
    _json.dump({"snapshot_id": "snap-seed"}, _f)
with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "copy_poll_state.json"), "w") as _f:
    _json.dump({"last_copy_poll_ms": int(_time.time() * 1000), "last_exchange_snapshot_refresh_ms": int(_time.time() * 1000), "last_exchange_snapshot_id": "snap-seed"}, _f)
import HL_Live_Copy_Service_Core as c
from test_core_proportional_reduction import ProportionalReductionRegression, W


class FlipFillWithRealDedupe(unittest.TestCase):
    """Runs a flip fill through the production fill handler with the REAL DedupeStore (no stub for accept/confirm)."""

    def test_flip_fill_reaches_send_in_order_with_real_dedupe(self):
        builder = ProportionalReductionRegression().setup_builder(10.0)
        fill = c.LeaderFill("flip-real", W, "BTC", "SELL", 100.0, 6.0, c.utc_now_ms(), "TEST", 0,
                            {"startPosition": "4", "dir": "Open Short"})
        sent, appended = [], []
        class Builder:
            def build_all(self, _fill, entry_block_reason=""): return builder.build_all(_fill, entry_block_reason)
            def build(self, _fill): return builder.build(_fill)
            def blocked_locally(self, *_args): return ""
        class Audit:
            def append_order_intent(self, intent): appended.append(intent.reduce_only_intended)
            def append_reconciliation(self, *_a, **_k): pass
            def has_fill_row(self, _fill_id): return True
        class Sender:
            def resting_entries_against(self, _fill): return []
            def cancel_resting_entries_against(self, _fill): return []
            def send_if_allowed(self, intent, _reason):
                sent.append(intent.reduce_only_intended)
                return False, "BLOCKED_TEST"
        core = c.LiveCopyCore.__new__(c.LiveCopyCore)
        core.intent_builder = Builder()
        core.intents_by_id = {}
        core.dedupe = c.DedupeStore()  # real store
        core.audit = Audit()
        core.sender = Sender()
        core._intent_inserts = 0
        core._past_send_keys = set()
        core._guard_key = lambda _fill: "guard"
        core._defer_unreadable_truth = lambda *_args: False
        core._append_send_terminal = lambda *_args: None
        core.cfg = type("Cfg", (), {"send_mode_now": lambda _self: "ON", "wallet_admission": lambda _self, _w: ""})()
        core.ledger = type("Ledger", (), {"classify_leader_side_for_wallet": lambda *_args: ("OPEN", "")})()
        core._leader_fill_seen_locked = lambda *_args: False
        core._send_lock = __import__("threading").Lock()
        core._idem_lock = __import__("threading").Lock()
        core._idem_accepted = set()
        core._admission_hold_logged = set()
        core._idem_duplicate_audited = set()
        core._prewarm_with_parity = lambda *_args: None
        core._read_fills_of_withdrawn_limits = lambda *_args: None
        core._apply_fills_of_withdrawn_limits = lambda *_args: None
        core._deferred_lock = __import__("threading").Lock()  # held-entry lock: a refused close holds the opening leg
        core._held_path = __import__("pathlib").Path(__import__("tempfile").mkdtemp()) / "held.json"
        core._start_held_entry_thread = lambda: None
        result = core._process_leader_fill_inner(fill, None, "")
        self.assertNotEqual(result[1], "PROCESS_EXCEPTION")
        self.assertEqual(appended, [True, False])  # rows persisted: close first, then the $12 entry
        self.assertEqual(sent, [True])  # Astra P1: a refused close holds the opening leg, not sent      # sends in build order


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FlipFillWithRealDedupe)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
