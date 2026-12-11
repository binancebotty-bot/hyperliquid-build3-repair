import os, tempfile, unittest
from pathlib import Path
os.environ.update({"HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(), "HL_LIVE_ENV_FILE": "missing.env", "HL_LIVE_SCOPE_SWEEP_THREAD": "0"})
import json as _json, time as _time  # a live cycle always has a fresh validated follower stamp; seed one (fail-closed gate)
with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "exchange_account_snapshot.json"), "w") as _f:
    _json.dump({"snapshot_id": "snap-seed"}, _f)
with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "copy_poll_state.json"), "w") as _f:
    _json.dump({"last_copy_poll_ms": int(_time.time() * 1000), "last_exchange_snapshot_refresh_ms": int(_time.time() * 1000), "last_exchange_snapshot_id": "snap-seed"}, _f)
import HL_Live_Copy_Service_Core as c
from test_core_proportional_reduction import ProportionalReductionRegression, W


class CrashNow(BaseException):
    """Simulates the process dying: not an Exception, so no handler inside the engine catches it."""


def make_core(d: Path, sent: list, crash_at: str = "", flushed: bool = False, attempts: list = None):
    """A LiveCopyCore-shaped object with the REAL DedupeStore on state_dir d; only I/O boundaries are stubbed."""
    builder = ProportionalReductionRegression().setup_builder(10.0)
    class Builder:
        def build_all(self, fill, entry_block_reason=""): return builder.build_all(fill, entry_block_reason)
        def build(self, fill): return builder.build(fill)
        def blocked_locally(self, *_a): return ""
    class Audit:
        def append_order_intent(self, intent):
            if crash_at == "intent":
                raise CrashNow()
        def append_reconciliation(self, *_a, **_k): pass
        def has_fill_row(self, _f): return True
    class Sender:
        def resting_entries_against(self, _f): return []
        def cancel_resting_entries_against(self, _f): return []
        def send_if_allowed(self, intent, _r):
            if crash_at == "send":  # dies before the send-attempt row: provably unsent
                raise CrashNow()
            if crash_at == "pending_send":  # the pending_send row is durable, the wire call never returns: possibly transmitted
                attempts.append(str(intent.fill.leader_fill_id))
                raise CrashNow()
            sent.append(intent.reduce_only_intended)
            return False, "BLOCKED_TEST"
    core = c.LiveCopyCore.__new__(c.LiveCopyCore)
    core.intent_builder = Builder()
    core.intents_by_id = {}
    core.dedupe = c.DedupeStore({}, state_dir=d)
    core.audit = Audit()
    core.sender = Sender()
    core._intent_inserts = 0
    core._past_send_keys = set()
    core._guard_key = lambda f: str(f.leader_fill_id)  # the real guard key is the exchange fill id
    core._defer_unreadable_truth = lambda *_a: False
    core._append_send_terminal = lambda *_a: None
    core.cfg = type("Cfg", (), {"send_mode_now": lambda _s: "ON", "wallet_admission": lambda _s, _w: ""})()
    core.ledger = type("Ledger", (), {"classify_leader_side_for_wallet": lambda *_a: ("OPEN", "")})()
    core._leader_fill_seen_locked = lambda *_a: False
    core._send_lock = __import__("threading").Lock()
    # real startup seeds the guard from SEND_ATTEMPTS: every durable attempt blocks a replay
    core._idem_seed = set(attempts or [])
    core._idem_lock = __import__("threading").Lock()
    core._idem_accepted = set(core._idem_seed)
    core._admission_hold_logged = set()
    core._idem_duplicate_audited = set()
    core._prewarm_with_parity = lambda *_a: None
    core._read_fills_of_withdrawn_limits = lambda *_a: None
    core._apply_fills_of_withdrawn_limits = lambda *_a: None
    return core


def fill_for(fid: str, side: str, d: str, start: str):
    return c.LeaderFill(fid, W, "BTC", side, 100.0, 6.0 if side == "SELL" else 6.0, c.utc_now_ms(), "TEST", 0,
                        {"startPosition": start, "dir": d})


class CrashRecoveryRealDedupe(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def run_fill(self, core, fill):
        # the handler accepts the fill itself, and confirms it once its intent is on record
        return core._process_leader_fill_inner(fill, None, "")

    def test_crash_before_intent_write_recovers_entry_once(self):
        fill = fill_for("crash-entry", "BUY", "Open Long", "4")  # same direction as the 10-long sleeve: one ADD intent
        sent = []
        core = make_core(self.d, sent, crash_at="intent")
        with self.assertRaises(CrashNow):
            self.run_fill(core, fill)
        core.dedupe.flush_jsonl()  # cycle-end state write lands before the process dies
        self.assertEqual(sent, [])
        restarted = make_core(self.d, sent)  # a fresh DedupeStore on the same files
        restarted._process_leader_fill_inner(fill, None, "")  # not in the persisted store: accepted and sent
        self.assertEqual(len(sent), 1, "sent once after recovery")

    def test_crash_after_intent_write_recovers_unsent_once(self):
        # intent on record, no send-attempt row, zero wire calls: provably unsent, so exactly one execution after restart
        fill = fill_for("crash-after-intent", "BUY", "Open Long", "4")
        sent = []
        core = make_core(self.d, sent, crash_at="send")
        with self.assertRaises(CrashNow):
            self.run_fill(core, fill)
        core.dedupe.flush_jsonl()
        self.assertEqual(sent, [])
        restarted = make_core(self.d, sent)
        restarted._process_leader_fill_inner(fill, None, "")
        self.assertEqual(len(sent), 1, "intent-only fill recovers as unsent: exactly one execution")

    def test_crash_after_pending_send_stays_unknown_zero_sends(self):
        # a durable pending_send row exists (possibly transmitted): replay is blocked, zero sends
        fill = fill_for("crash-pending", "BUY", "Open Long", "4")
        sent, attempts = [], []
        core = make_core(self.d, sent, crash_at="pending_send", attempts=attempts)
        with self.assertRaises(CrashNow):
            self.run_fill(core, fill)
        core.dedupe.flush_jsonl()
        restarted = make_core(self.d, sent, attempts=attempts)
        restarted._process_leader_fill_inner(fill, None, "")
        self.assertEqual(sent, [], "SEND_OUTCOME_UNKNOWN: replay blocked, never sent twice")

    def test_close_crash_before_intent_recovers_close_once(self):
        fill = fill_for("crash-close", "SELL", "Close Long", "10")
        sent = []
        core = make_core(self.d, sent, crash_at="intent")
        with self.assertRaises(CrashNow):
            self.run_fill(core, fill)
        core.dedupe.flush_jsonl()
        restarted = make_core(self.d, sent)
        restarted._process_leader_fill_inner(fill, None, "")  # the close is replayed, not lost
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent, [True], "the close is reduce-only")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CrashRecoveryRealDedupe)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
