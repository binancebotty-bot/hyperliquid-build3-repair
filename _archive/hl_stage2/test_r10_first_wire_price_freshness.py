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
              journal=False, fail_terminal=False, cache_age_ms=0, age_override="5"):
        clock = [100_000]
        mode_now = ["ON"]
        orders, waits = [], []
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
                if row.get("status") == "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_STALE":
                    raise OSError("synthetic terminal fsync failure")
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
        gateway._already_resting_block = Mock(return_value=None)
        gateway._resting_entry_result = Mock(return_value=(False, "FIXTURE_RESTING", {"exchange_called": True}))
        gateway._settle_owed_drain = Mock()
        gateway._note_exchange_rate_limit = Mock()
        def order(coin, buy, qty, px, order_type, reduce_only=False, cloid=None):
            orders.append((px, buy, order_type, reduce_only))
            return {"status": "ok", "response": {"data": {"statuses": [
                {"filled": {"totalSz": str(qty), "avgPx": str(px), "oid": 3001}}]}}}
        gateway._get_exchange_client = lambda *_a: SimpleNamespace(order=order)
        mid = {"px": {"BTC": 100.0}, "ms": clock[0] - cache_age_ms, "scope": ("",)}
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
               "HL_LIVE_MIDS_MAX_AGE_SEC": age_override, "HL_LIVE_MIDS_CACHE_TTL_SEC": "60" if cache_age_ms else "2",
               "HL_LIVE_MISSED_ENTRY_RULE": "1"}
        if journal:
            env["HL_LIVE_TEST_LOCAL_BLOCK_SEND_ATTEMPT"] = "1"  # no synthetic duplicate even if enabled
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, env), \
                patch.multiple(c, utc_now_ms=lambda: clock[0], _FOLLOWER_MIDS=mid,
                               follower_dex_scope=lambda: ("",), HLAccount=object, HLExchange=object,
                               LEADER_NETWORK="testnet", FOLLOWER_NETWORK="testnet", _sdk_cloid=lambda value: value,
                               SEND_ATTEMPTS_CSV=Path(d) / "send.csv",
                               RECONCILIATION_CSV=Path(d) / "recon.csv", log_error=lambda *_a: None):
            result = gateway.send_if_allowed(intent) if journal else gateway._send_real(intent, {})
            if journal:
                rows = c.read_csv_rows(c.SEND_ATTEMPTS_CSV)
                reconciliation = c.read_csv_rows(c.RECONCILIATION_CSV)
        if result[1] == "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_UNAVAILABLE":
            self.assertFalse(waits)
            gateway._begin_pending_send.assert_not_called()
            return orders, result
        self.assertEqual(waits, [lifecycle != "EXIT"])
        gateway._begin_pending_send.assert_called_once()
        self.assertEqual(gateway._begin_pending_send.call_args.args[1:3],
                         ("Gtc", "REAL_GTC") if leader_px == 99.0 else ("Ioc", "REAL_IOC"))
        if journal:
            return orders, result, rows, reconciliation
        return orders, result

    def test_override_cannot_extend_warmed_entry_mid_beyond_five_seconds(self):
        orders, (ok, status, _) = self.drive("ENTRY", "BUY", 0, cache_age_ms=5000, age_override="60")
        self.assertTrue(ok, status)
        self.assertEqual(len(orders), 1)
        self.assertAlmostEqual(orders[0][0], 100.2)
        orders, (ok, status, details) = self.drive("ENTRY", "BUY", 0, cache_age_ms=5001, age_override="60")
        self.assertFalse(ok)
        self.assertEqual(status, "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_UNAVAILABLE")
        self.assertFalse(orders)
        self.assertFalse(details["exchange_called"])

    def test_expiry_after_first_attempt_pacing_cannot_borrow_new_cache_time(self):
        for lifecycle, side in (("ENTRY", "BUY"), ("ADD", "SELL")):
            with self.subTest(lifecycle=lifecycle):
                orders, (_, status, details) = self.drive(lifecycle, side, 5001, cache_replaced=True)
                self.assertEqual(orders, [])
                self.assertFalse(details["exchange_called"])
                self.assertTrue(details.get("write_reconciliation"))
                self.assertTrue(details["timing"].get("_terminal_row_written"))
                self.assertIn("FOLLOWER_PRICE", status)
                self.assertFalse(details["timing"]["_physical_order_called"])

    def test_stale_price_cannot_place_first_missed_entry_gtc(self):
        orders, (_, status, details) = self.drive("ENTRY", "BUY", 5001, leader_px=99.0)
        self.assertEqual(orders, [])
        self.assertIn("FOLLOWER_PRICE", status)
        self.assertFalse(details["exchange_called"])
        self.assertTrue(details.get("write_reconciliation"))

    def test_real_wrapper_pairs_stale_prepared_gtc_and_no_wire_terminal(self):
        orders, (ok, status), rows, reconciliation = self.drive(
            "ENTRY", "BUY", 5001, leader_px=99.0, journal=True)
        self.assertFalse(ok)
        self.assertEqual(orders, [])
        self.assertEqual(status, "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_STALE")
        self.assertEqual([r["status"] for r in rows], ["pending_send", status])
        pending, terminal = rows
        for row in (pending, terminal):
            self.assertEqual(row["attempt_id"], c.generate_attempt_id("first-intent"))
            self.assertEqual(row["cloid"], c.generate_cloid("first-intent"))
            self.assertEqual(row["order_type"], "REAL_GTC")
            self.assertEqual(row["exchange_order_id"], "")
            self.assertEqual(row["exchange_call_started_ms"], "")
        self.assertIn("tif=Gtc", pending["notes"])
        self.assertEqual(terminal["terminal_state"], "FOLLOWER_PRICE_STALE_BEFORE_WIRE")
        self.assertEqual(terminal["operator_action"], "NO_SEND_FOLLOWER_PRICE_UNAVAILABLE")
        self.assertEqual(len(reconciliation), 1)
        self.assertEqual(reconciliation[0]["engine_can_send"], "False")

    def test_terminal_write_failure_keeps_pending_gtc_without_synthetic_replacement(self):
        orders, (ok, status), rows, reconciliation = self.drive(
            "ENTRY", "BUY", 5001, leader_px=99.0, journal=True, fail_terminal=True)
        self.assertFalse(ok)
        self.assertFalse(orders)
        self.assertEqual(status, "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_STALE")
        self.assertEqual([(r["status"], r["order_type"], r["cloid"]) for r in rows],
                         [("pending_send", "REAL_GTC", c.generate_cloid("first-intent"))])
        self.assertEqual(len(reconciliation), 1)
        self.assertIn("pending", reconciliation[0]["notes"].lower())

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
                orders, (_, _, details) = self.drive("ENTRY", "BUY", 100, mode=mode)
                self.assertEqual(orders, [])
                self.assertFalse(details["exchange_called"])

    def test_exit_remains_unpaced_and_not_blocked_by_entry_age(self):
        orders, (ok, status, _) = self.drive("EXIT", "SELL", 5001, mode="CLOSE")
        self.assertTrue(ok, status)
        self.assertEqual(len(orders), 1)
        self.assertTrue(orders[0][3])
