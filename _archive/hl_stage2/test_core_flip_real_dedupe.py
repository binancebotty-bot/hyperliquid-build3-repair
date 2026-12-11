import os, tempfile, threading, unittest
from pathlib import Path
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

    def test_refused_close_has_only_close_intent_and_durably_held_open_with_real_dedupe(self):
        state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        held_path = state / "held.json"
        builder = ProportionalReductionRegression().setup_builder(10.0)
        fill = c.LeaderFill("flip-real", W, "BTC", "SELL", 100.0, 6.0, c.utc_now_ms(), "TEST", 0,
                            {"startPosition": "4", "dir": "Open Short"})
        sent, appended, custody_at_send = [], [], []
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
                custody_at_send.append((intent.intent_id, held_path.read_text(encoding="utf-8")))
                return False, "BLOCKED_TEST"
        core = c.LiveCopyCore.__new__(c.LiveCopyCore)
        core.intent_builder = Builder()
        core.intents_by_id = {}
        core.dedupe = c.DedupeStore(state_dir=state)  # real, isolated store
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
        core._send_lock = threading.Lock()
        core._idem_lock = threading.Lock()
        core._deferred_lock = threading.Lock()
        core._held_path = held_path
        core._start_held_entry_thread = lambda: None  # test owns scheduling; production persistence remains real
        core._idem_accepted = set()
        core._admission_hold_logged = set()
        core._idem_duplicate_audited = set()
        core._prewarm_with_parity = lambda *_args: None
        core._read_fills_of_withdrawn_limits = lambda *_args: None
        core._apply_fills_of_withdrawn_limits = lambda *_args: None
        result = core._process_leader_fill_inner(fill, None, "")
        self.assertEqual(result[:2], (False, "BLOCKED_TEST"))
        self.assertEqual(len(custody_at_send), 1)
        close_id, snapshot = custody_at_send[0]
        records = _json.loads(snapshot)
        self.assertEqual(len(records), 1, "opening custody must be on disk before the close")
        held_fill, opening, _ = c._held_entry_from_record(records[0])
        self.assertEqual(held_fill.leader_fill_id, f"{fill.leader_fill_id}:open")
        self.assertEqual(c.classify_send_lifecycle(opening), "ENTRY")
        self.assertIn(f"flip_close={close_id};", opening.notes)
        self.assertEqual(appended, [True])  # only the close reaches the intent audit before settlement
        self.assertEqual(sent, [True])      # a refused close must never release the flip open
        self.assertEqual(len(_json.loads(held_path.read_text(encoding="utf-8"))), 1)
        self.assertTrue(core.dedupe.flush_jsonl())
        self.assertFalse(c.DedupeStore(state_dir=state).accept_leader(fill.leader_fill_id),
                         "reopened real dedupe store lost the confirmed leader fill")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FlipFillWithRealDedupe)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
