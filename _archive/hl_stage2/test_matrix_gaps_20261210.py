"""Matrix gap regressions. Run alone: python -m unittest -v test_matrix_gaps_20261210.
No network, credentials, engine launch or production files. The mainnet tests
simulate only the policy variable; both actual endpoint configurations remain testnet.
"""
import importlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch


class ReachedSafeBoundary(Exception):
    pass


class MatrixGapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.tmp = Path(cls.stack.enter_context(tempfile.TemporaryDirectory()))
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("HL_", "TELEGRAM", "GITHUB", "TG_"))}
        env.update(HL_LEADER_NETWORK="testnet", HL_FOLLOWER_NETWORK="testnet",
                   HL_LIVE_ENV_FILE=str(cls.tmp / "absent.env"),
                   HL_LIVE_AUDIT_DIR=str(cls.tmp),
                   HL_LIVE_CONFIG_FILE=str(cls.tmp / "config.json"),
                   HL_LIVE_SOURCE_FILLS=str(cls.tmp / "source.csv"),
                   HL_LIVE_WS_ENABLED="0", HL_LIVE_SCOPE_SWEEP_THREAD="0",
                   HL_LIVE_PREWARM_SYMBOL_META="0", HL_LIVE_PREWARM_SDK_CLIENT="0")
        cls.stack.enter_context(patch.dict(os.environ, env, clear=True))
        cls.attempts = []

        def forbidden(*args, **kwargs):
            cls.attempts.append("network")
            raise AssertionError("offline matrix: network access forbidden")

        for method in ("connect", "connect_ex", "sendto"):
            cls.stack.enter_context(patch.object(socket.socket, method, forbidden))
        for method in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "create_connection"):
            cls.stack.enter_context(patch.object(socket, method, forbidden))
        if "HL_Live_Copy_Service_Core" in sys.modules:
            raise AssertionError("run matrix tests in their own fresh process")
        cls.c = importlib.import_module("HL_Live_Copy_Service_Core")
        if cls.c.FOLLOWER_NETWORK != "testnet" or cls.c.LEADER_NETWORK != "testnet":
            raise AssertionError("matrix requires testnet endpoint configuration")

    def tearDown(self):
        self.assertEqual(self.attempts, [], "unexpected network access was attempted")

    def _intent(self, wallet, lifecycle, side, size=1.0, price=100.0, before=0.0, net=0.0):
        c = self.c
        self.seq = getattr(self, "seq", 0) + 1
        ident = self._testMethodName + "-" + str(self.seq)
        close = lifecycle in ("EXIT", "REDUCE")
        direction = "LONG" if before > 0 else "SHORT" if before < 0 else "FLAT"
        fill = c.LeaderFill(ident, wallet, "BTC", side, price, size, c.utc_now_ms(),
                            "TEST", raw={"dir": ("Close " if close else "Open ") +
                                        ("Long" if (side == "SELL") == close else "Short")})
        return c.Intent(ident, fill, side, size, price * size, "LIVE", "fixed",
                        "EXIT_ALLOWED" if close else "ENTRY_ALLOWED", lifecycle,
                        c.ManualLedger.sleeve_id(wallet, "BTC"), "", direction, before, net,
                        close, close, c.utc_now_ms(), "lifecycle=" + lifecycle + ";")

    def _world(self, sleeves=(), external=0.0, mid=100.0):
        """Book actual per-leader fills; only replace external facts and the final wire."""
        c = self.c
        alpha, beta = "0x" + "a" * 40, "0x" + "b" * 40
        self.seq = getattr(self, "seq", 0) + 1
        prefix = self._testMethodName + "-" + str(self.seq)
        c.atomic_write_json(c.LIVE_CONFIG_FILE, {
            "auto_send_enabled": True,
            "global_controls": {"send_mode": "ON", "marketable_bps": 5,
                                "max_close_adverse_diff_pct": 1.0, "min_notional": 1,
                                "min_24h_notional_usd": 0, "symbol_blocklist": []},
            "wallets": {w: {"enabled": True, "mode": "ON", "copy_mode": "fixed",
                            "fixed_notional": 100, "enabled_at_ms": 1}
                        for w in (alpha, beta)}})
        for path in (c.STANDING_CLOSES_FILE, c.RESTING_ENTRY_ORDERS_FILE):
            c.atomic_write_json(path, {})
        ledger = c.ManualLedger(path=self.tmp / (prefix + ".json"))
        for wallet, quantity, price in sleeves:
            side = "BUY" if quantity > 0 else "SELL"
            opening = self._intent(wallet, "ENTRY", side, abs(quantity), price)
            ledger.apply_copy_fill(opening, {"side": side, "size": abs(quantity),
                                           "price": price, "copy_fill_id": opening.intent_id})
            self.assertEqual(ledger.sleeve(wallet, "BTC")["avg_entry_px"], price)
        exchange_net = ledger.coin_net("BTC") + external
        gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), ledger)
        gw.owed = c.OwedCloseQueue(self.tmp / (prefix + "-owed.json"))
        # Old base still has these proof seams; do not replace the actual gate.
        gw._audit_proof_block_reason = lambda: ""
        gw._persisted_exchange_positions = lambda: ({"BTC": exchange_net}, "")
        gw._fresh_exchange_net = lambda coin: exchange_net
        gw._kick_close_reservation_recovery = lambda: None
        gw._resolve_coin = lambda coin: {"ok": True, "sdk_coin": "BTC", "raw_coin": "BTC",
            "sz_decimals": 3, "price_max_decimals": 2, "perp_dexs": [""],
            "sdk_order_compatible": True, "min_order_value_usd": 10, "min_size": 0.001}
        gw._get_exchange_client = lambda *a, **k: object()
        gw._exchange_client_has_symbol = lambda *a, **k: True
        # These unrelated SDK/meta validators are not the ownership/tolerance logic.
        gw._validate_final_wire_order = lambda *a, **k: (True, {})
        gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
        calls = []
        def record(exchange, coin, buy, size, px, tif, reduce_only, *args, **kwargs):
            calls.append({"coin": coin, "buy": buy, "size": size, "px": px,
                          "tif": tif, "reduce_only": reduce_only})
            result = {"resting": {"oid": 1001}} if tif.lower() == "gtc" else {
                "filled": {"oid": 1002, "totalSz": str(size), "avgPx": str(px)}}
            return {"status": "ok", "response": {"type": "order", "data": {"statuses": [result]}}}
        gw._place_order = record
        return gw, ledger, calls

    def _send(self, gw, intent, mid):
        c = self.c
        before = len(c.read_csv_rows(c.RECONCILIATION_CSV))
        with ExitStack() as stack:
            stack.enter_context(patch.object(c, "follower_mid", return_value=mid))
            stack.enter_context(patch.object(c, "follower_position_mark", return_value=0))
            stack.enter_context(patch.dict(os.environ, {
                "HL_LIVE_HL_PRIVATE_KEY": "NOT_A_KEY", "HL_LIVE_LIQ_PARITY": "0",
                "HL_LIVE_UNEXPLAINED_WAIT_SEC": "0", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0"}))
            stack.enter_context(patch.object(c, "HLAccount", object()))
            stack.enter_context(patch.object(c, "HLExchange", object()))
            result = gw.send_if_allowed(intent)
        rows = [r for r in c.read_csv_rows(c.RECONCILIATION_CSV)[before:]
                if r.get("intent_id") == intent.intent_id
                and r.get("leader_wallet") == intent.fill.leader_wallet]
        return result, rows

    def _assert_wire(self, calls, tif, side, size=1.0, price=None):
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(calls[0]["tif"].lower(), tif.lower(), calls)
        self.assertEqual(calls[0]["buy"], side == "BUY", calls)
        self.assertEqual(calls[0]["size"], size, calls)
        if price is not None:
            self.assertAlmostEqual(calls[0]["px"], price)

    def test_open_within_header_tolerance_sends(self):
        alpha = "0x" + "a" * 40
        for side, mid in (("BUY", 100.5), ("SELL", 99.5)):
            with self.subTest(side=side):
                gw, ledger, calls = self._world()
                result, rows = self._send(gw, self._intent(alpha, "ENTRY", side), mid)
                self._assert_wire(calls, "Ioc", side)
                self.assertTrue(result[0], result)
                if side == "BUY":
                    self.assertGreaterEqual(calls[0]["px"], mid, calls)
                    self.assertLessEqual(calls[0]["px"], 101, calls)
                else:
                    self.assertLessEqual(calls[0]["px"], mid, calls)
                    self.assertGreaterEqual(calls[0]["px"], 99, calls)

    def test_open_better_than_header_tolerance_sends(self):
        alpha = "0x" + "a" * 40
        for side, mid in (("BUY", 95), ("SELL", 105)):
            with self.subTest(side=side):
                gw, _, calls = self._world()
                result, _ = self._send(gw, self._intent(alpha, "ENTRY", side), mid)
                self._assert_wire(calls, "Ioc", side)
                self.assertTrue(result[0], result)

    def test_open_outside_header_tolerance_rests_leader_price_and_alerts(self):
        alpha = "0x" + "a" * 40
        for side, mid in (("BUY", 102), ("SELL", 98)):
            with self.subTest(side=side):
                gw, _, calls = self._world()
                intent = self._intent(alpha, "ENTRY", side)
                result, rows = self._send(gw, intent, mid)
                self._assert_wire(calls, "Gtc", side, price=100)
                self.assertTrue(result[0], result)
                self.assertTrue(any(r.get("terminal_state") == "ENTRY_LIMIT_RESTING_PRICE_MOVED"
                                    or r.get("status") == "ENTRY_LIMIT_RESTING_PRICE_MOVED"
                                    for r in rows), rows)
                self.assertTrue(any(r.get("leader_wallet") == alpha and
                                    r.get("intent_id") == intent.intent_id
                                    for r in gw.resting_entries()), gw.resting_entries())

    def _close_case(self, side, mid, own_entry, other_entry, tif, alert=None):
        alpha, beta = "0x" + "a" * 40, "0x" + "b" * 40
        signed = 1.0 if side == "SELL" else -1.0
        gw, ledger, calls = self._world(((alpha, signed, own_entry), (beta, signed * 2, other_entry)))
        intent = self._intent(alpha, "EXIT", side, 1, before=signed, net=signed * 3)
        result, rows = self._send(gw, intent, mid)
        self._assert_wire(calls, tif, side, price=100 if tif == "Gtc" else None)
        self.assertEqual(ledger.wallet_coin_position(beta, "BTC"), signed * 2)
        if alert:
            self.assertTrue(any(r.get("status") == alert for r in rows), rows)
        if tif == "Gtc":
            self.assertIn(intent.sleeve_id, gw._standing_closes)
            self.assertNotIn(self.c.ManualLedger.sleeve_id(beta, "BTC"), gw._standing_closes)
        else:
            self.assertTrue(result[0], result)

    def test_close_within_header_tolerance_sends_own_sleeve(self):
        self._close_case("SELL", 99.5, 105, 80, "Ioc")
        self._close_case("BUY", 100.5, 95, 120, "Ioc")

    def test_close_outside_tolerance_profitable_own_sleeve_sends(self):
        # Opposite PnL on another leader's sleeve must not decide this leader's close.
        self._close_case("SELL", 90, 80, 110, "Ioc")
        self._close_case("BUY", 110, 120, 90, "Ioc")

    def test_close_outside_tolerance_loss_own_sleeve_rests_and_alerts(self):
        self._close_case("SELL", 90, 105, 80, "Gtc", "CLOSE_OUTSIDE_TOLERANCE_REST")
        self._close_case("BUY", 110, 95, 120, "Gtc", "CLOSE_OUTSIDE_TOLERANCE_REST")

    def test_no_accurate_open_price_fails_loudly_without_order(self):
        alpha = "0x" + "a" * 40
        gw, _, calls = self._world()
        result, rows = self._send(gw, self._intent(alpha, "ENTRY", "BUY"), 0)
        self.assertFalse(result[0], result)
        self.assertEqual(calls, [])
        self.assertTrue(any(("PRICE" in str(r.get("status", "")).upper()
                             or "PRICE" in str(r.get("terminal_state", "")).upper())
                            and r.get("action") and r.get("notes") for r in rows), rows)

    def _fresh_snapshot(self, stamp_ms):
        """Write a validated snapshot stamp and matching snapshot file, both in the temp dir."""
        snap_id = "snap-" + self._testMethodName
        copy_state = self.tmp / (self._testMethodName + "-copy_poll_state.json")
        snap_file = self.tmp / (self._testMethodName + "-snapshot.json")
        self.c.atomic_write_json(copy_state, {"last_exchange_snapshot_refresh_ms": stamp_ms,
                                              "last_exchange_snapshot_id": snap_id})
        self.c.atomic_write_json(snap_file, {"snapshot_id": snap_id})
        return copy_state, snap_file

    def test_user_owned_coin_does_not_veto_leader_entry_or_adopt_external_size(self):
        alpha, beta = "0x" + "a" * 40, "0x" + "b" * 40
        gw, ledger, calls = self._world(((beta, 2, 80),), external=3)
        seed = self._intent(alpha, "ENTRY", "BUY", net=2)
        builder = self.c.IntentBuilder(gw.cfg, ledger)
        copy_state, snap_file = self._fresh_snapshot(self.c.utc_now_ms())
        with patch.object(self.c, "COPY_POLL_STATE_FILE", copy_state), \
                patch.object(self.c, "EXCHANGE_ACCOUNT_SNAPSHOT_FILE", snap_file), \
                patch.object(self.c, "follower_mid", return_value=100), \
                patch.object(builder, "follower_exposure",
                             return_value={"ok": True, "by_coin": {"BTC": {"net": 5}}}):
            intent = builder.build(seed.fill)
        self.assertTrue(intent.send_allowed, (intent.decision, intent.reason))
        self.assertEqual(intent.copy_size, 1)
        result, _ = self._send(gw, intent, 100)
        self._assert_wire(calls, "Ioc", "BUY")
        self.assertTrue(result[0], result)
        ledger.apply_copy_fill(intent, {"side": "BUY", "size": 1, "price": 100,
                                       "copy_fill_id": intent.intent_id})
        self.assertEqual(ledger.wallet_coin_position(alpha, "BTC"), 1)
        self.assertEqual(ledger.wallet_coin_position(beta, "BTC"), 2)
        self.assertEqual(ledger.coin_net("BTC"), 3)

    def test_stale_snapshot_still_blocks_leader_entry_on_user_owned_coin(self):
        alpha, beta = "0x" + "a" * 40, "0x" + "b" * 40
        gw, ledger, _calls = self._world(((beta, 2, 80),), external=3)
        seed = self._intent(alpha, "ENTRY", "BUY", net=2)
        builder = self.c.IntentBuilder(gw.cfg, ledger)
        stale = self.c.utc_now_ms() - 10 * 60 * 1000
        copy_state, snap_file = self._fresh_snapshot(stale)
        with patch.object(self.c, "COPY_POLL_STATE_FILE", copy_state), \
                patch.object(self.c, "EXCHANGE_ACCOUNT_SNAPSHOT_FILE", snap_file), \
                patch.object(self.c, "follower_mid", return_value=100):
            intent = builder.build(seed.fill)
        self.assertFalse(intent.send_allowed)
        self.assertEqual(intent.reason, "COPY_POLL_STALE")

    def test_owned_close_with_external_inventory_sends_only_leaders_own_size(self):
        alpha, beta = "0x" + "a" * 40, "0x" + "b" * 40
        gw, ledger, calls = self._world(((alpha, 1, 80), (beta, 2, 80)), external=3)
        intent = self._intent(alpha, "EXIT", "SELL", size=4, before=1, net=3)
        result, _ = self._send(gw, intent, 100)
        self._assert_wire(calls, "Ioc", "SELL", size=1)
        self.assertTrue(result[0], result)
        ledger.apply_copy_fill(intent, {"side": "SELL", "size": 1, "price": 100,
                                       "copy_fill_id": intent.intent_id})
        self.assertEqual(ledger.wallet_coin_position(alpha, "BTC"), 0)
        self.assertEqual(ledger.wallet_coin_position(beta, "BTC"), 2)
        self.assertEqual(ledger.coin_net("BTC"), 2)

    def test_mainnet_confirmation_required_at_start_and_physical_order(self):
        c = self.c
        exchange = Mock()
        with patch.object(c, "FOLLOWER_NETWORK", "mainnet"), \
             patch.object(c, "MAINNET_ORDERS_CONFIRMED", False), \
             patch.object(c._XNET, "claim_network_stamp") as stamp, \
             patch.object(sys, "argv", ["core", "--once"]):
            with self.assertRaisesRegex(SystemExit, "MAINNET_FOLLOWER_NOT_CONFIRMED"):
                c.main()
            stamp.assert_not_called()
            for lifecycle in ("ENTRY", "EXIT"):
                with self.subTest(lifecycle=lifecycle):
                    with self.assertRaisesRegex(RuntimeError, "MAINNET_FOLLOWER_NOT_CONFIRMED"):
                        c.SenderGateway._place_order(object(), exchange, "BTC", True,
                                                     1.0, 100.0, "Ioc", False,
                                                     lifecycle=lifecycle)
            exchange.order.assert_not_called()

    def test_explicit_mainnet_flag_reaches_only_mocked_start_boundary(self):
        c = self.c
        # Simulated policy branch only. The engine stops before any network or state mutation.
        with patch.object(c, "FOLLOWER_NETWORK", "mainnet"), \
             patch.object(c, "MAINNET_ORDERS_CONFIRMED", False), \
             patch.object(c._XNET, "claim_network_stamp", side_effect=ReachedSafeBoundary), \
             patch.object(sys, "argv", ["core", "--once", "--confirm-mainnet-follower"]):
            with self.assertRaises(ReachedSafeBoundary):
                c.main()
            self.assertIs(c.MAINNET_ORDERS_CONFIRMED, True)

    def test_ten_active_leaders_allowed_eleventh_loudly_refused_before_engine(self):
        c = self.c
        self.assertEqual(c.MAX_WALLETS, 10)
        path = self.tmp / "config.json"
        for count in (10, 11):
            with self.subTest(count=count):
                wallets = {"0x%040x" % i: {"mode": "LIVE", "enabled": True}
                           for i in range(1, count + 1)}
                path.write_text(json.dumps({"wallets": wallets, "global_controls": {}}))
                with ExitStack() as stack:
                    for name in ("acquire_global_instance_lock", "acquire_instance_lock",
                                 "install_core_attribution_hooks"):
                        stack.enter_context(patch.object(c, name))
                    stack.enter_context(patch.object(c._XNET, "claim_network_stamp"))
                    stack.enter_context(patch.object(c._XNET, "stamp_state_refusal", return_value=""))
                    stack.enter_context(patch.object(c, "sender_key_check", return_value={"ok": True}))
                    stack.enter_context(patch.object(c, "MAINNET_ORDERS_CONFIRMED", False))
                    stack.enter_context(patch.object(sys, "argv", ["core", "--once"]))
                    engine = stack.enter_context(patch.object(c, "LiveCopyCore", side_effect=ReachedSafeBoundary))
                    if count == 10:
                        with self.assertRaises(ReachedSafeBoundary):
                            c.main()
                        engine.assert_called_once()
                    else:
                        with self.assertRaisesRegex(SystemExit, "TOO_MANY_ACTIVE_WALLETS"):
                            c.main()
                        engine.assert_not_called()

    def test_external_inventory_does_not_give_unowned_leader_close_authority(self):
        alpha, beta = "0x" + "a" * 40, "0x" + "b" * 40
        gw, ledger, calls = self._world(((beta, 2, 80),), external=1)
        intent = self._intent(alpha, "EXIT", "SELL", size=3, net=2)
        result, rows = self._send(gw, intent, 100)
        self.assertFalse(result[0], result)
        self.assertEqual(calls, [])
        self.assertEqual(ledger.wallet_coin_position(alpha, "BTC"), 0)
        self.assertEqual(ledger.wallet_coin_position(beta, "BTC"), 2)
        self.assertEqual(ledger.coin_net("BTC"), 2)

    def test_environment_override_cannot_raise_hard_wallet_cap(self):
        # A fresh process reads the actual import-time configuration; no live startup.
        code = """import sys
def guard(event, args):
    if event.startswith("socket.") and event != "socket.__new__":
        raise AssertionError("offline matrix child socket attempt: " + event)
sys.addaudithook(guard)
import HL_Live_Copy_Service_Core as c
assert c.MAX_WALLETS == 10, c.MAX_WALLETS
"""
        env = dict(os.environ, HL_LIVE_WS_MAX_WALLETS="11")
        result = subprocess.run([sys.executable, "-c", code], env=env,
                                cwd=str(Path(__file__).resolve().parent),
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
