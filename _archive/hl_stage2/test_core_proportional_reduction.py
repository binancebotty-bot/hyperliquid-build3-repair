import os, tempfile, unittest
os.environ.update({"HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(), "HL_LIVE_ENV_FILE": "missing.env", "HL_LIVE_SCOPE_SWEEP_THREAD": "0"})
import json as _json, time as _time  # a live cycle always has a fresh validated follower stamp; seed one (fail-closed gate)
with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "exchange_account_snapshot.json"), "w") as _f:
    _json.dump({"snapshot_id": "snap-seed"}, _f)
with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "copy_poll_state.json"), "w") as _f:
    _json.dump({"last_copy_poll_ms": int(_time.time() * 1000), "last_exchange_snapshot_refresh_ms": int(_time.time() * 1000), "last_exchange_snapshot_id": "snap-seed"}, _f)
import HL_Live_Copy_Service_Core as c

W = "0x" + "a" * 40

class ProportionalReductionRegression(unittest.TestCase):
    def setup_builder(self, follower_position):
        cfg = c.ConfigManager()
        cfg.wallet_cfg = lambda _w: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 12.0}
        cfg.wallet_enabled = lambda _w: True
        cfg.wallet_admission = lambda _w: ""
        cfg.wallet_mode = lambda _w: "ON"
        cfg.copy_mode = lambda _w: "fixed"
        cfg.fixed_notional = lambda _w: 12.0
        cfg.is_symbol_allowed = lambda _coin: (True, "")
        ledger = c.ManualLedger()
        sleeve = ledger.sleeve(W, "BTC")
        sleeve.update({"signed_size": follower_position, "direction": "LONG" if follower_position > 0 else "SHORT", "position_id": "p", "opened_by_intent_id": "i"})
        return c.IntentBuilder(cfg, ledger)

    def intent(self, builder, leader_start, leader_size):
        fill = c.LeaderFill("f", W, "BTC", "SELL", 100.0, leader_size, c.utc_now_ms(), "TEST", 0,
                            {"startPosition": str(leader_start), "dir": "Close Long"})
        return builder.build(fill)

    def test_partial_leader_reduction_scales_follower_reduction(self):
        builder = self.setup_builder(10.0)
        intent = self.intent(builder, 4.0, 2.0)
        self.assertAlmostEqual(intent.copy_size, 5.0)
        self.assertTrue(intent.reduce_only_intended)
        self.assertLessEqual(intent.copy_size, abs(intent.wallet_position_before))

    def test_missing_start_position_closes_capped_at_follower_sleeve(self):
        # INTENDED CHANGE (candidate-11): closes are never blocked. With no startPosition and no flat proof the close
        # is reduce-only and capped at the follower's own position. It is never an open and never more than the sleeve.
        builder = self.setup_builder(10.0)
        fill = c.LeaderFill("f", W, "BTC", "SELL", 100.0, 2.0, c.utc_now_ms(), "TEST", 0,
                            {"dir": "Close Long"})
        intent = builder.build(fill)
        self.assertEqual(intent.decision, "EXIT_ALLOWED")
        self.assertEqual(intent.copy_size, 10.0)
        self.assertTrue(intent.reduce_only_intended)
        self.assertIn("CLOSE_UNPROVEN_START_CAPPED_AT_FOLLOWER_POSITION", intent.notes)

    def test_reduction_never_crosses_zero(self):
        builder = self.setup_builder(3.0)
        intent = self.intent(builder, 4.0, 3.0)
        self.assertLessEqual(intent.copy_size, 3.0)
        self.assertGreaterEqual(intent.wallet_position_before + c.ManualLedger.signed_delta(intent.copy_side, intent.copy_size), 0.0)
        self.assertTrue(intent.reduce_only_intended)

    def test_full_close_only_when_leader_fill_flattens_leader(self):
        partial = self.intent(self.setup_builder(10.0), 4.0, 2.0)
        full = self.intent(self.setup_builder(10.0), 2.0, 2.0)
        self.assertEqual(partial.copy_size, 5.0)
        self.assertEqual(full.copy_size, 10.0)
        self.assertTrue(full.reduce_only_intended)

    def flat_exit(self, builder, start_position, leader_size, raw_extra=None, side="SELL"):
        raw = {"startPosition": start_position, "dir": "Close Long"}
        raw.update(raw_extra or {})
        fill = c.LeaderFill("bad-exit", W, "BTC", side, 100.0, leader_size, c.utc_now_ms(), "TEST", 0, raw)
        return builder.build(fill)

    def test_malformed_exit_start_position_without_flat_proof_closes_capped_at_sleeve(self):
        # INTENDED CHANGE (candidate-11): see test_missing_start_position_closes_capped_at_follower_sleeve.
        for start_position in ("not-a-position", "NaN", "inf", 10**400, True, {}, []):
            with self.subTest(start_position=repr(start_position)):
                intent = self.flat_exit(self.setup_builder(10.0), start_position, 2.0)
                self.assertEqual(intent.decision, "EXIT_ALLOWED")
                self.assertEqual(intent.copy_size, 10.0)
                self.assertTrue(intent.send_allowed)
                self.assertTrue(intent.reduce_only_intended)
                self.assertIn("CLOSE_UNPROVEN_START_CAPPED_AT_FOLLOWER_POSITION", intent.notes)

    def test_leader_flat_with_bad_start_closes_engine_sleeve_reduce_only(self):
        for build_all in (False, True):
            with self.subTest(build_all=build_all):
                builder = self.setup_builder(10.0)
                fill = c.LeaderFill("flat-exit", W, "BTC", "SELL", 100.0, 2.0, c.utc_now_ms(), "TEST", 0,
                                    {"startPosition": "NaN", "dir": "Close Long", "leader_flat": True})
                intent = builder.build_all(fill)[0] if build_all else builder.build(fill)
                self.assertEqual(intent.decision, "EXIT_ALLOWED")
                self.assertEqual(intent.copy_size, 10.0)
                self.assertEqual(intent.copy_notional, 1000.0)
                self.assertTrue(intent.reduce_only_intended)
                self.assertTrue(intent.send_allowed)
                self.assertIn("CLOSE_SIZE_FALLBACK_INVALID_START_POSITION", intent.notes)

    def test_leader_position_after_zero_is_a_flat_proof(self):
        fill_raw = {"startPosition": 10**400, "dir": "Close Long", "leader_position_after": "0"}
        fill = c.LeaderFill("flat-after", W, "BTC", "SELL", 100.0, 2.0, c.utc_now_ms(), "TEST", 0, fill_raw)
        intent = self.setup_builder(10.0).build(fill)
        self.assertEqual(intent.decision, "EXIT_ALLOWED")
        self.assertEqual(intent.copy_size, 10.0)

    def test_partial_reduction_with_bad_start_closes_capped_at_sleeve_and_is_flagged(self):
        # INTENDED CHANGE (candidate-11). Known trade-off: with the fraction unknown, a partial leader cut closes the
        # follower's whole sleeve (reduce-only). Flagged in the notes so it can be reviewed.
        intent = self.flat_exit(self.setup_builder(10.0), "NaN", 0.5)
        self.assertEqual(intent.decision, "EXIT_ALLOWED")
        self.assertEqual(intent.copy_size, 10.0)
        self.assertTrue(intent.send_allowed)
        self.assertIn("CLOSE_UNPROVEN_START_CAPPED_AT_FOLLOWER_POSITION", intent.notes)

    def test_leader_flat_fallback_never_closes_more_than_engine_sleeve(self):
        intent = self.flat_exit(self.setup_builder(3.0), "NaN", 9.0, {"leader_flat": True})
        self.assertEqual(intent.copy_size, 3.0)
        self.assertLessEqual(intent.copy_size, abs(intent.wallet_position_before))

    def test_leader_flat_fallback_with_no_engine_sleeve_closes_nothing(self):
        intent = self.flat_exit(self.setup_builder(0.0), "NaN", 2.0, {"leader_flat": True})
        self.assertEqual(intent.copy_size, 0.0)
        self.assertFalse(intent.send_allowed)

    def test_exit_boolean_start_position_without_flat_proof_closes_capped_at_sleeve(self):
        # INTENDED CHANGE (candidate-11): see test_missing_start_position_closes_capped_at_follower_sleeve.
        for build_all in (False, True):
            with self.subTest(build_all=build_all):
                builder = self.setup_builder(10.0)
                fill = c.LeaderFill("bool-exit", W, "BTC", "SELL", 100.0, 0.5, c.utc_now_ms(), "TEST", 0,
                                    {"startPosition": True, "dir": "Close Long"})
                intent = (builder.build_all(fill)[0] if build_all else builder.build(fill))
                self.assertEqual(intent.decision, "EXIT_ALLOWED")
                self.assertEqual(intent.copy_size, 10.0)
                self.assertTrue(intent.reduce_only_intended)

    def test_every_malformed_start_position_shape_opens_fail_closed(self):
        builder = self.setup_builder(0.0)
        shapes = ["not-a-position", "", "NaN", "inf", True, False, {}, [], 10**400, object()]
        for shape in shapes:
            with self.subTest(start_position=repr(shape)):
                fill = c.LeaderFill("bad-open", W, "BTC", "BUY", 100.0, 1.0, c.utc_now_ms(), "TEST", 0,
                                    {"startPosition": shape, "dir": "Open Long"})
                intents = builder.build_all(fill)
                self.assertEqual(len(intents), 1)
                self.assertEqual(intents[0].decision, "UNRESOLVED")
                self.assertEqual(intents[0].copy_size, 0.0)
                self.assertFalse(intents[0].reduce_only_intended)

    def test_missing_start_position_open_is_still_allowed(self):
        builder = self.setup_builder(0.0)
        fill = c.LeaderFill("open-no-start", W, "BTC", "BUY", 100.0, 1.0, c.utc_now_ms(), "TEST", 0,
                            {"dir": "Open Long"})
        intent = builder.build_all(fill)[0]
        self.assertNotEqual(intent.decision, "UNRESOLVED")

    def test_malformed_start_position_blocks_an_open_too(self):
        builder = self.setup_builder(0.0)
        fill = c.LeaderFill("bad-open", W, "BTC", "BUY", 100.0, 1.0, c.utc_now_ms(), "TEST", 0,
                            {"startPosition": "not-a-position", "dir": "Open Long"})
        intent = builder.build_all(fill)[0]
        self.assertEqual(intent.decision, "UNRESOLVED")
        self.assertEqual(intent.copy_size, 0.0)
        self.assertEqual(intent.copy_notional, 0.0)
        self.assertFalse(intent.reduce_only_intended)

    def test_flip_build_all_returns_reduce_then_fixed_notional_open(self):
        builder = self.setup_builder(10.0)
        fill = c.LeaderFill("flip", W, "BTC", "SELL", 100.0, 6.0, c.utc_now_ms(), "TEST", 0,
                            {"startPosition": "4", "dir": "Open Short"})
        intents = builder.build_all(fill)
        self.assertEqual(len(intents), 2)
        self.assertEqual(intents[0].copy_size, 10.0)
        self.assertTrue(intents[0].reduce_only_intended)
        self.assertEqual(intents[1].copy_notional, 12.0)
        self.assertFalse(intents[1].reduce_only_intended)

    def test_production_fill_handler_processes_and_sends_flip_intents_in_order(self):
        builder = self.setup_builder(10.0)
        fill = c.LeaderFill("flip", W, "BTC", "SELL", 100.0, 6.0, c.utc_now_ms(), "TEST", 0,
                            {"startPosition": "4", "dir": "Open Short"})
        close_open = []
        sent = []
        class Builder:
            def build_all(self, _fill, entry_block_reason=""): return builder.build_all(_fill, entry_block_reason)
            def build(self, _fill): return builder.build(_fill)
            def blocked_locally(self, *_args): return ""
        class Audit:
            def append_order_intent(self, intent): close_open.append(("persist", intent.reduce_only_intended))
            def has_fill_row(self, _fill_id): return True
        class Dedupe:
            live_start_ms = 0
            processed = set()
            def accept_leader(self, _fid): return True
            def confirm_leader(self, _fid): pass
            def pre_enable(self, _w, _ts): return False
        class Sender:
            def resting_entries_against(self, _fill): return []
            def cancel_resting_entries_against(self, _fill): return []
            def send_if_allowed(self, intent, _reason):
                sent.append(intent.reduce_only_intended)
                return False, "BLOCKED_TEST"
        core = c.LiveCopyCore.__new__(c.LiveCopyCore)
        core.intent_builder = Builder()
        core.intents_by_id = {}
        core.dedupe = Dedupe()
        core.audit = Audit()
        core.sender = Sender()
        core._intent_inserts = 0
        core._past_send_keys = set()
        core._guard_key = lambda _fill: "guard"
        core._defer_unreadable_truth = lambda *_args: False
        core._append_send_terminal = lambda *_args: None
        core._process_leader_fill = lambda *_args: None
        # Exercise the production caller directly with its lock and lifecycle dependencies bypassed.
        core._send_lock = __import__("threading").Lock()
        core._idem_lock = __import__("threading").Lock()
        core._idem_accepted = set()
        core._admission_hold_logged = set()
        core._idem_duplicate_audited = set()
        core._leader_fill_seen_locked = lambda *_args: False
        core.cfg = type("Cfg", (), {"send_mode_now": lambda _self: "OFF", "wallet_admission": lambda _self, _w: ""})()
        core.ledger = type("Ledger", (), {"classify_leader_side_for_wallet": lambda *_args: ("OPEN", "")})()
        core._prewarm_with_parity = lambda *_args: None
        core._read_fills_of_withdrawn_limits = lambda *_args: None
        core._apply_fills_of_withdrawn_limits = lambda *_args: None
        core._send_lock = type("Lock", (), {"__enter__": lambda _s: None, "__exit__": lambda *_a: None})()
        core._deferred_lock = __import__("threading").Lock()  # held-entry lock: a refused close holds the opening leg
        core._held_path = __import__("pathlib").Path(__import__("tempfile").mkdtemp()) / "held.json"
        core._start_held_entry_thread = lambda: None
        result = core._process_leader_fill_inner(fill, None, "")
        self.assertEqual(close_open, [("persist", True), ("persist", False)])
        self.assertEqual(sent, [True])  # Astra P1: a refused close holds the opening leg, not sent

    def test_reversal_does_not_close_follower_more_than_leader_reduction(self):
        builder = self.setup_builder(10.0)
        intent = self.intent(builder, 2.0, 3.0)
        self.assertEqual(intent.decision, "UNRESOLVED")
        self.assertEqual(intent.copy_size, 0.0)
        self.assertFalse(intent.reduce_only_intended)

    def test_unproven_start_close_never_exceeds_sleeve(self):
        for sleeve in (0.5, 3.0, 10.0):
            with self.subTest(sleeve=sleeve):
                intent = self.flat_exit(self.setup_builder(sleeve), "NaN", 9.0)
                self.assertLessEqual(intent.copy_size, sleeve)
                self.assertLessEqual(intent.copy_size, abs(intent.wallet_position_before))

    def test_unproven_start_close_never_opens_a_position(self):
        # a flat follower has nothing to close: the close must send nothing, and must never become an open
        for sleeve in (0.0,):
            with self.subTest(sleeve=sleeve):
                intent = self.flat_exit(self.setup_builder(sleeve), "NaN", 9.0)
                self.assertEqual(intent.copy_size, 0.0)
                self.assertFalse(intent.send_allowed)
                self.assertFalse(intent.reduce_only_intended)

    def test_unproven_start_close_on_short_sleeve_is_a_buy_reduction_only(self):
        intent = self.flat_exit(self.setup_builder(-4.0), "NaN", 2.0, side="BUY")
        self.assertEqual(intent.copy_side, "BUY")
        self.assertEqual(intent.copy_size, 4.0)
        self.assertTrue(intent.reduce_only_intended)
        self.assertLessEqual(intent.copy_size, abs(intent.wallet_position_before))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ProportionalReductionRegression)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
