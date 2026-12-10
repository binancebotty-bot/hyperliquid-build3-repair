"""Matrix gap regressions. Run alone: python -m unittest -v test_matrix_gaps_20261210.
No network, credentials, engine launch or production files. The mainnet tests
simulate only the policy variable; both actual endpoint configurations remain testnet.
"""
import importlib
import json
import os
import socket
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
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

    def _mid_cache(self, age):
        c = self.c
        now = 100_000
        return (patch.object(c, "utc_now_ms", return_value=now),
                patch.object(c, "follower_dex_scope", return_value=[""]),
                patch.object(c, "_FOLLOWER_MIDS",
                             {"px": {"BTC": 100.0}, "ms": now - age, "scope": [""]}),
                patch.object(c._XNET, "post_many", return_value=[{"ok": False}]))

    def test_follower_mid_5000ms_inclusive_5001ms_rejected(self):
        c = self.c
        for age, expected in ((4999, 100.0), (5000, 100.0), (5001, 0.0)):
            with self.subTest(age=age), ExitStack() as stack:
                for context in self._mid_cache(age):
                    stack.enter_context(context)
                self.assertEqual(c.follower_mid("BTC"), expected)

    def test_entry_and_add_with_stale_mid_never_reach_order_boundary(self):
        c = self.c
        wallet = "0x" + "a" * 40
        gw = c.SenderGateway.__new__(c.SenderGateway)
        gw.ledger = None
        gw._kick_close_reservation_recovery = Mock()
        gw._resolve_coin = Mock(return_value={"ok": True, "sdk_coin": "BTC",
                                             "sz_decimals": 3, "price_max_decimals": 2})
        gw._symbol_reject_circuit_active = Mock(return_value=False)
        gw.cfg = SimpleNamespace(marketable_bps=lambda: 20)
        gw._place_order = Mock(side_effect=AssertionError("unexpected wire order"))
        gw._get_exchange_client = Mock(side_effect=AssertionError("unexpected exchange client"))
        with ExitStack() as stack:
            for context in self._mid_cache(5001):
                stack.enter_context(context)
            # Non-key sentinel merely passes the presence check; no signing SDK or client.
            stack.enter_context(patch.dict(os.environ, {"HL_LIVE_HL_PRIVATE_KEY": "NOT_A_KEY"}))
            stack.enter_context(patch.object(c, "HLAccount", object()))
            stack.enter_context(patch.object(c, "HLExchange", object()))
            for lifecycle in ("ENTRY", "ADD"):
                with self.subTest(lifecycle=lifecycle):
                    fill = c.LeaderFill("mid-" + lifecycle, wallet, "BTC", "BUY",
                                        100.0, 1.0, 100_000, "TEST")
                    intent = SimpleNamespace(intent_id="mid-" + lifecycle, fill=fill,
                                             notes="lifecycle=" + lifecycle,
                                             copy_side="BUY", copy_size=1.0)
                    ok, status, result = gw._send_real(intent, {})
                    self.assertFalse(ok)
                    self.assertEqual(status, "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_UNAVAILABLE")
                    self.assertFalse(result["exchange_called"])
            gw._place_order.assert_not_called()
            gw._get_exchange_client.assert_not_called()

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
        c = self.c
        alpha, beta = "0x" + "a" * 40, "0x" + "b" * 40
        ledger = c.ManualLedger(path=self.tmp / "ownership.json")
        ledger.sleeve(beta, "BTC")["signed_size"] = 2.0
        ledger._recompute_net(ledger.data)
        gw = c.SenderGateway.__new__(c.SenderGateway)
        gw.ledger = ledger
        gw.owed = c.OwedCloseQueue(self.tmp / "owed.json")
        gw._standing_closes = {}
        gw._audit_proof_block_reason = lambda: ""
        gw._persisted_exchange_positions = lambda: ({"BTC": 3.0}, "")
        gw._hold_close_no_ownership = Mock()
        fill = c.LeaderFill("foreign", alpha, "BTC", "SELL", 100.0, 3.0, 100_000, "TEST")
        intent = SimpleNamespace(intent_id="foreign", fill=fill, copy_side="SELL",
                                 copy_size=3.0, notes="lifecycle=EXIT", reduce_only_intended=True,
                                 wallet_position_before=0.0,
                                 sleeve_id=c.ManualLedger.sleeve_id(alpha, "BTC"))
        allowed, detail = gw._pre_send_ownership_gate(intent)
        self.assertFalse(allowed)
        self.assertFalse(detail["exchange_called"])
        self.assertEqual(gw._cap_close_wire_size(intent, 3.0, 3), 0.0)
        self.assertEqual(ledger.wallet_coin_position(alpha, "BTC"), 0.0)
        self.assertEqual(ledger.wallet_coin_position(beta, "BTC"), 2.0)
        self.assertEqual(ledger.coin_net("BTC"), 2.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
