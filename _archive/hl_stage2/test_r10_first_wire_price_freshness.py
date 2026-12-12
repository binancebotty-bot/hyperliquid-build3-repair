"""R10 normal first-attempt send through real pricing and wire admission, no exchange."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

IMPORT_TMP = tempfile.mkdtemp(prefix="r10-first-wire-")
with patch.dict(os.environ, {"HL_LIVE_AUDIT_DIR": IMPORT_TMP,
                             "HL_LIVE_ENV_FILE": os.path.join(IMPORT_TMP, "missing.env"),
                             "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
                             "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet"}):
    import HL_Live_Copy_Service_Core as c

W = "0x" + "a" * 40


class NormalFirstAttemptPrice(unittest.TestCase):
    def drive(self, lifecycle, side, elapsed, mode="ON", cache_replaced=False, leader_px=100.0,
              journal=False, fail_terminal=False, acquisition="valid", duplicate=False):
        clock = [100_000]
        mode_now = ["ON"]
        orders, waits = [], []
        failed_terminals = []
        cfg = SimpleNamespace(marketable_bps=lambda: c.ConfigManager.marketable_bps(cfg), max_close_adverse_diff_pct=lambda: 0, min_notional=lambda: 0)
        cfg.global_controls = {}
        cfg.send_mode_now = lambda: mode_now[0]
        self.assertEqual(cfg.marketable_bps(), 20)
        gateway = object.__new__(c.SenderGateway)
        gateway.cfg, gateway.ledger = cfg, None
        gateway.audit = c.AuditLogWriter() if journal else Mock()
        cfg.master_switch_now = lambda: mode_now[0] != "OFF"
        cfg.liq_parity_enabled = lambda: False
        gateway.sender_key_invalid = ""
        gateway.leader_reduced_since = lambda _f: 0
        gateway._pending_close_for_add = gateway._close_fault_block = gateway._one_sided_book_block = lambda _i: ""
        gateway._pre_send_ownership_gate = lambda _i: (True, {})
        gateway._append_latency_warning_if_needed = Mock()
        if fail_terminal:
            append = gateway.audit.append_send_attempt
            def fail_after_prepare(row):
                if row.get("status") == "ORDER_RESTING" and not failed_terminals:
                    failed_terminals.append(dict(row))
                    raise OSError("synthetic first terminal fsync failure")
                append(row)
            gateway.audit.append_send_attempt = fail_after_prepare
        gateway._resolve_coin = lambda coin: dict(ok=True, sdk_coin=coin, sz_decimals=3, price_max_decimals=2,
                                                   sdk_order_compatible=True, min_order_value_usd=1, min_size=0)
        gateway._symbol_reject_circuit_active = lambda _r: False
        gateway._pre_exchange_asset_safety = gateway._validate_final_wire_order = lambda *_a: (True, {})
        gateway._exchange_client_has_symbol = lambda *_a: True
        gateway._ensure_margin_mode = lambda *_a: None
        gateway._withdraw_standing_close = lambda _e, _i, qty, *_a: (qty, None)
        gateway._close_wire_plan = lambda _i, qty, *_a: (True, qty, "")
        gateway._merge_pending_close = lambda _i, qty, *_a: (qty, 0.0)
        gateway._exit_min_notional_uplift = lambda _i, qty, *_a: qty
        gateway._begin_pending_send = Mock(wraps=gateway._begin_pending_send) if journal else Mock()
        if not journal:
            gateway._append_real_attempt = Mock()
        gateway._flag_entry_filled_after_reduce = Mock()
        gateway._note_sender_key_rejection = Mock()
        gateway._pending_close_settle_sent = Mock()
        if duplicate:
            gateway.resting_entry_for = Mock(return_value={"oid": "3000", "side": "BUY",
                                                           "size": 1.0, "limit_px": 99.0})
        else:
            gateway._already_resting_block = Mock(return_value=None)
        gateway._register_resting_entry = Mock()
        gateway._settle_owed_drain = Mock()
        gateway._note_exchange_rate_limit = Mock()
        def order(coin, buy, qty, px, order_type, reduce_only=False, cloid=None):
            orders.append((px, buy, order_type, reduce_only, qty, cloid))
            record = ({"resting": {"oid": 3001}} if order_type["limit"]["tif"] == "Gtc"
                      else {"filled": {"totalSz": str(qty), "avgPx": str(px), "oid": 3001}})
            return {"status": "ok", "response": {"data": {"statuses": [record]}}}
        gateway._get_exchange_client = lambda *_a: SimpleNamespace(order=order)
        mid = {"px": {"BTC": 100.0}, "ms": clock[0], "scope": ("",)}
        if acquisition == "missing":
            mid["px"] = {"OTHER": 100.0}  # fresh scope, requested BTC absent
        elif acquisition == "expired":
            mid["ms"] -= 5001
        elif acquisition == "unstamped":
            mid["ms"] = 0
        def wait(paced):
            waits.append(paced)
            clock[0] += elapsed
            mode_now[0] = mode
            if cache_replaced:
                mid.update(px={"BTC": 101.0}, ms=clock[0])
        gateway._reserve_exchange_order_slot = wait
        fill = c.LeaderFill("first-fixture", W, "BTC", side, leader_px, 1.0, clock[0], "TEST")
        intent = SimpleNamespace(fill=fill, intent_id="first-intent", notes=f"lifecycle={lifecycle}",
                                 reason=lifecycle, copy_side=side, copy_size=1.0, copy_notional=100,
                                 wallet_position_before=1, reduce_only_intended=(lifecycle == "EXIT"),
                                 sleeve_id=f"{W}|BTC", position_id="fixture", coin_net_before=0,
                                 send_allowed=True, created_at_ms=clock[0])
        env = {"HL_LIVE_HL_PRIVATE_KEY": "synthetic-presence-marker-not-a-key",
               "HL_LIVE_MIDS_MAX_AGE_SEC": "5", "HL_LIVE_MIDS_CACHE_TTL_SEC": "2",
               "HL_LIVE_MISSED_ENTRY_RULE": "1"}
        if journal:
            env["HL_LIVE_TEST_LOCAL_BLOCK_SEND_ATTEMPT"] = "1"  # no synthetic duplicate even if enabled
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, env), \
                patch.multiple(c, utc_now_ms=lambda: clock[0], _FOLLOWER_MIDS=mid,
                               follower_dex_scope=lambda: ("",), HLAccount=object, HLExchange=object,
                               LEADER_NETWORK="testnet", FOLLOWER_NETWORK="testnet", _sdk_cloid=lambda value: value,
                               SEND_ATTEMPTS_CSV=Path(d) / "send.csv",
                               RECONCILIATION_CSV=Path(d) / "recon.csv", log_error=lambda *_a: None):
            # Acquisition-negative cases exercise the real snapshot validator
            # on an injected cache result, not a refresh-failure policy.
            if acquisition != "valid":
                with patch.object(c, "_refresh_follower_mid_cache", return_value=mid):
                    result = gateway._send_real(intent, {})
            else:
                result = gateway.send_if_allowed(intent) if journal else gateway._send_real(intent, {})
            if journal:
                rows = c.read_csv_rows(c.SEND_ATTEMPTS_CSV)
                reconciliation = c.read_csv_rows(c.RECONCILIATION_CSV)
        if acquisition != "valid" or duplicate:
            self.assertEqual(waits, [])
            gateway._begin_pending_send.assert_not_called()
            gateway._append_real_attempt.assert_not_called()
            gateway._register_resting_entry.assert_not_called()
            if duplicate:
                gateway.resting_entry_for.assert_called_once_with(W, "BTC", "BUY")
                gateway.audit.append_reconciliation.assert_called_once()
                args, kwargs = gateway.audit.append_reconciliation.call_args
                self.assertEqual(args, ("RESTING_ENTRY_GAP", "OPEN_UNTIL_RESTING_FILLS"))
                self.assertEqual(kwargs["terminal_state"], "MISSED_ENTRY_ALREADY_RESTING")
                self.assertIn("resting order 3000", kwargs["notes"])
                self.assertIn("intent_id=first-intent", kwargs["notes"])
            return orders, result
        self.assertEqual(waits, [lifecycle != "EXIT"])
        gateway._begin_pending_send.assert_called_once()
        self.assertEqual(gateway._begin_pending_send.call_args.args[1:3],
                         ("Gtc", "REAL_GTC") if leader_px == 99.0 else ("Ioc", "REAL_IOC"))
        if journal:
            if elapsed == -1:
                gateway._register_resting_entry.assert_not_called()
            else:
                gateway._register_resting_entry.assert_called_once()
            self.assertEqual(len(failed_terminals), int(fail_terminal))
            if fail_terminal:
                # The first physical terminal append failed. The outer wrapper
                # must retry that same attempt, never synthesize a new one.
                self.assertEqual([r["status"] for r in rows], ["pending_send", "ORDER_RESTING"])
                for key in ("intent_id", "attempt_id", "cloid", "exchange_order_id"):
                    self.assertEqual(str(failed_terminals[0][key]), rows[-1][key])
            return orders, result, rows, reconciliation
        if orders:
            gateway._append_real_attempt.assert_called_once()
            prepared = gateway._begin_pending_send.call_args.args
            _, terminal_status, terminal = gateway._append_real_attempt.call_args.args
            px, buy, order_type, reduce_only, qty, cloid = orders[0]
            self.assertEqual(prepared[1], order_type["limit"]["tif"])
            self.assertEqual(prepared[3:6], (px, qty, cloid))
            self.assertEqual(terminal_status, "ORDER_RESTING" if prepared[1] == "Gtc" else "ORDER_FILLED")
            self.assertEqual(str(terminal["oid"]), "3001")
            self.assertEqual(terminal["limit_px"], px)
            self.assertEqual(terminal["wire_size"], qty)
            self.assertEqual(terminal["timing"]["send_attempt_id"], c.generate_attempt_id("first-intent"))
            self.assertEqual(terminal["timing"]["send_cloid"], c.generate_cloid("first-intent"))
        return orders, result

    def test_accepted_first_attempt_keeps_original_price_after_pacing(self):
        for lifecycle, side, expected in (("ENTRY", "BUY", 100.2), ("ADD", "SELL", 99.8)):
            for replaced in (False, True):
                with self.subTest(lifecycle=lifecycle, cache_replaced=replaced):
                    orders, (ok, status, details) = self.drive(
                        lifecycle, side, 5001, cache_replaced=replaced)
                    self.assertTrue(ok, status)
                    self.assertEqual(status, "ORDER_FILLED")
                    self.assertEqual(orders, [(expected, side == "BUY", {"limit": {"tif": "Ioc"}},
                                               False, 1.0, c.generate_cloid("first-intent"))])
                    self.assertTrue(details["exchange_called"])
                    self.assertTrue(details["timing"]["_terminal_row_written"])
                    self.assertTrue(details["timing"]["_physical_order_called"])
                    self.assertEqual(details["timing"]["exchange_call_started_ms"], 105001)
                    self.assertEqual(str(details["oid"]), "3001")

    def test_accepted_slow_nonjournal_missed_entry_gtc_stays_passive(self):
        orders, (ok, status, details) = self.drive("ENTRY", "BUY", 5001, leader_px=99.0)
        self.assertTrue(ok, status)
        self.assertEqual(status, "ORDER_RESTING")
        self.assertEqual(orders, [(99.0, True, {"limit": {"tif": "Gtc"}}, False,
                                   1.0, c.generate_cloid("first-intent"))])
        self.assertEqual(str(details["oid"]), "3001")
        self.assertTrue(details["exchange_called"])
        self.assertTrue(details["timing"]["_physical_order_called"])
        self.assertTrue(details["timing"]["_terminal_row_written"])
        self.assertEqual(details["terminal_state"], "ENTRY_LIMIT_RESTING_PRICE_MOVED")

    def test_acquisition_negatives_never_prepare_or_send(self):
        for lifecycle, side in (("ENTRY", "BUY"), ("ADD", "SELL")):
            for acquisition in ("missing", "expired", "unstamped"):
                with self.subTest(lifecycle=lifecycle, acquisition=acquisition):
                    orders, (ok, status, details) = self.drive(
                        lifecycle, side, 5001, acquisition=acquisition)
                    self.assertFalse(ok)
                    self.assertEqual(orders, [])
                    self.assertEqual(status, "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_UNAVAILABLE")
                    self.assertFalse(details["exchange_called"])
                    self.assertEqual(details["terminal_state"], "FOLLOWER_PRICE_UNAVAILABLE")

    def test_duplicate_passive_gtc_is_still_named_no_send(self):
        orders, (ok, status, details) = self.drive(
            "ENTRY", "BUY", 5001, leader_px=99.0, duplicate=True)
        self.assertFalse(ok)
        self.assertEqual(orders, [])
        self.assertEqual(status, "SEND_NOT_ATTEMPTED_MISSED_ENTRY_ALREADY_RESTING")
        self.assertFalse(details["exchange_called"])
        self.assertEqual(details["terminal_state"], "MISSED_ENTRY_ALREADY_RESTING")

    def assert_slow_passive_gtc(self, orders, result, rows, reconciliation):
        self.assertEqual(result, (True, "ORDER_RESTING"))
        self.assertEqual(orders, [(99.0, True, {"limit": {"tif": "Gtc"}}, False,
                                   1.0, c.generate_cloid("first-intent"))])
        self.assertEqual([r["status"] for r in rows], ["pending_send", "ORDER_RESTING"])
        pending, terminal = rows
        for row in (pending, terminal):
            self.assertEqual(row["intent_id"], "first-intent")
            self.assertEqual(row["leader_fill_id"], "first-fixture")
            self.assertEqual(row["leader_wallet"], W)
            self.assertEqual(row["attempt_id"], c.generate_attempt_id("first-intent"))
            self.assertEqual(row["cloid"], c.generate_cloid("first-intent"))
            self.assertEqual(row["side"], "BUY")
            self.assertEqual(float(row["limit_price"]), 99.0)
            self.assertEqual(float(row["copy_size"]), 1.0)
        self.assertEqual(pending["order_type"], "REAL_GTC")
        self.assertIn("tif=Gtc", pending["notes"])
        self.assertEqual(pending["exchange_order_id"], "")
        self.assertEqual(pending["exchange_call_started_ms"], "")
        self.assertEqual(terminal["exchange_order_id"], "3001")
        self.assertEqual(int(terminal["exchange_call_started_ms"]), 105001)
        self.assertEqual(int(terminal["exchange_call_finished_ms"]), 105001)
        # Final order_type labeling is a separate historical issue; the
        # prepared GTC and actual SDK TIF above prove the passive route.
        self.assertEqual(len([r for r in reconciliation
                              if r["event"] == "MISSED_ENTRY_TOLERANCE"
                              and r["status"] == "OPEN_OUTSIDE_TOLERANCE_REST_AT_LEADER"
                              and r["intent_id"] == "first-intent"]), 1)
        self.assertFalse(any(r.get("terminal_state") == "FOLLOWER_PRICE_STALE_BEFORE_WIRE"
                             for r in reconciliation))

    def test_real_wrapper_pairs_slow_prepared_gtc_and_resting_terminal(self):
        self.assert_slow_passive_gtc(*self.drive(
            "ENTRY", "BUY", 5001, leader_px=99.0, journal=True))

    def test_first_terminal_write_failure_retries_same_gtc_without_second_wire(self):
        self.assert_slow_passive_gtc(*self.drive(
            "ENTRY", "BUY", 5001, leader_px=99.0, journal=True, fail_terminal=True))

    def test_first_attempt_clock_rollback_keeps_prepared_no_wire_identity(self):
        # The quote was acquired at 100000, accepted and prepared there.
        # The fake pacing seam moves only the local clock back one ms.
        for lifecycle, side, price in (("ENTRY", "BUY", 100.2), ("ADD", "SELL", 99.8)):
            with self.subTest(lifecycle=lifecycle):
                orders, (ok, status), rows, reconciliation = self.drive(
                    lifecycle, side, -1, journal=True)
                self.assertFalse(ok)
                self.assertEqual(orders, [])
                self.assertEqual(status, "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_STALE")
                self.assertEqual([r["status"] for r in rows], ["pending_send", status])
                pending, terminal = rows
                for row in rows:
                    self.assertEqual(row["intent_id"], "first-intent")
                    self.assertEqual(row["leader_fill_id"], "first-fixture")
                    self.assertEqual(row["leader_wallet"], W)
                    self.assertEqual(row["attempt_id"], c.generate_attempt_id("first-intent"))
                    self.assertEqual(row["cloid"], c.generate_cloid("first-intent"))
                    self.assertEqual(row["order_type"], "REAL_IOC")
                    self.assertEqual(row["side"], side)
                    self.assertEqual(float(row["limit_price"]), price)
                    self.assertEqual(float(row["copy_size"]), 1.0)
                    self.assertEqual(row["exchange_order_id"], "")
                    self.assertEqual(row["exchange_call_started_ms"], "")
                    self.assertEqual(row["exchange_call_finished_ms"], "")
                self.assertEqual(int(pending["created_at_ms"]), 100000)
                self.assertEqual(int(terminal["created_at_ms"]), 99999)
                self.assertIn("tif=Ioc", pending["notes"])
                self.assertEqual(terminal["terminal_state"], "FOLLOWER_PRICE_STALE_BEFORE_WIRE")
                self.assertEqual(terminal["operator_action"], "NO_SEND_FOLLOWER_PRICE_UNAVAILABLE")
                evidence = "fetched_ms=100000; wire_ms=99999; valid_through_ms=105000"
                self.assertIn(evidence, terminal["error"])
                self.assertEqual(len(reconciliation), 1)
                row = reconciliation[0]
                self.assertEqual(row["intent_id"], "first-intent")
                self.assertEqual(row["leader_fill_id"], "first-fixture")
                self.assertEqual(row["leader_wallet"], W)
                self.assertEqual(row["terminal_state"], terminal["terminal_state"])
                self.assertEqual(row["engine_can_send"], "False")
                self.assertIn(evidence, row["notes"])
                self.assertIn("no order sent", row["notes"])

    def test_fresh_boundary_preserves_default_band_on_both_sides(self):
        for lifecycle, side, expected in (("ENTRY", "BUY", 100.2), ("ADD", "SELL", 99.8)):
            with self.subTest(side=side):
                orders, (ok, status, _) = self.drive(lifecycle, side, 5000)
                self.assertTrue(ok, status)
                self.assertEqual(len(orders), 1)
                self.assertAlmostEqual(orders[0][0], expected)

    def test_off_and_close_only_still_refuse_entries_after_wait(self):
        for mode in ("OFF", "CLOSE"):
            with self.subTest(mode=mode):
                orders, (ok, _, details) = self.drive("ENTRY", "BUY", 5001, mode=mode)
                self.assertFalse(ok)
                self.assertEqual(orders, [])
                self.assertFalse(details["exchange_called"])
                reason = "MASTER_REAL_ORDERS_OFF" if mode == "OFF" else "ENTRY_BLOCKED_GLOBAL_CLOSE_ONLY"
                self.assertIn(reason, details["error"])

    def test_exit_remains_unpaced_and_not_blocked_by_entry_age(self):
        orders, (ok, status, _) = self.drive("EXIT", "SELL", 5001, mode="CLOSE")
        self.assertTrue(ok, status)
        self.assertEqual(len(orders), 1)
        self.assertTrue(orders[0][3])
