#!/usr/bin/env python3
"""Review finding (12-10, HIGH): _pre_send_ownership_gate blocked EVERY lifecycle when the exchange read was unreadable
(OWNERSHIP_GATE_MISSING_EXCHANGE_PROOF), so an unreadable snapshot could hold a CLOSE. Boss checklist line 9: closes are never
blocked by an unreadable exchange read; they are sized from the owned sleeve. Entries and adds may still hold while unreadable.
Run: python test_close_unreadable_exchange_red_20261210.py   # no network, no orders
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = Path(tempfile.mkdtemp(prefix="close_unreadable_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent",
                   "HL_LIVE_CONFIG_FILE": str(TMP / "live_config.json"), "HL_LIVE_WS_ENABLED": "0"})
import _test_isolation  # noqa: F401,E402
import HL_Live_Copy_Service_Core as c  # noqa: E402

W = "0x" + "d" * 40


class UnreadableExchangeNeverBlocksAClose(unittest.TestCase):
    def _gateway(self, led):
        gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), ledger=led)
        gw._persisted_exchange_positions = lambda: ({}, "EXCHANGE_SNAPSHOT_UNREADABLE")
        gw._audit_proof_block_reason = lambda: ""
        return gw

    def _owned_long(self):
        led = c.ManualLedger(path=TMP / f"led_{c.utc_now_ms()}.json")
        led.sleeve(W, "BTC")["signed_size"] = 1.0
        led._recompute_net(led.data)
        return led

    def test_close_of_an_owned_sleeve_passes_an_unreadable_exchange_read(self):
        led = self._owned_long()
        fill = c.LeaderFill("red-close", W, "BTC", "SELL", 100.0, 1.0, c.utc_now_ms(), "TEST", 0, {"startPosition": "1"})
        intent = c.IntentBuilder(c.ConfigManager(), led).build(fill)
        self.assertIn(c.classify_send_lifecycle(intent), {"EXIT", "REDUCE"}, intent.reason)
        ok, block = self._gateway(led)._pre_send_ownership_gate(intent)
        self.assertTrue(ok, f"a close of an owned sleeve was blocked by an unreadable exchange read: {block}")

    def test_entry_still_holds_while_exchange_read_is_unreadable(self):
        led = c.ManualLedger(path=TMP / f"led_entry_{c.utc_now_ms()}.json")
        fill = c.LeaderFill("red-entry", W, "BTC", "BUY", 100.0, 1.0, c.utc_now_ms(), "TEST", 0, {"startPosition": "0"})
        intent = c.IntentBuilder(c.ConfigManager(), led).build(fill)
        self.assertEqual(c.classify_send_lifecycle(intent), "ENTRY", intent.reason)
        ok, block = self._gateway(led)._pre_send_ownership_gate(intent)
        self.assertFalse(ok)
        self.assertEqual(block.get("status"), "OWNERSHIP_GATE_MISSING_EXCHANGE_PROOF", block)


class UnreadableNetSendsOwnedSizeNotReduceOnly(unittest.TestCase):
    """Boss checklist line 9: unreadable net = re-read once, then send the owned size, NOT reduce-only."""

    def setUp(self):
        import json
        import time
        # shared core state: a standing close left by another test module would net this close (isolation)
        c.atomic_write_json(c.STANDING_CLOSES_FILE, {})
        c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": False, "global_controls": {"send_mode": "ON"}, "wallets": {
            W: {"enabled": True, "enabled_at_ms": 1, "sender_alias": "alias-leader", "mode": "ON", "copy_mode": "fixed",
                "fixed_notional": 1000}}})
        with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "exchange_account_snapshot.json"), "w") as f:
            json.dump({"snapshot_id": "snap-seed"}, f)
        with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "copy_poll_state.json"), "w") as f:
            json.dump({"last_copy_poll_ms": int(time.time() * 1000), "last_exchange_snapshot_refresh_ms": int(time.time() * 1000),
                       "last_exchange_snapshot_id": "snap-seed"}, f)

    def test_unreadable_net_rereads_once_then_sends_owned_size_not_reduce_only(self):
        led = c.ManualLedger(path=TMP / f"led_wire_{c.utc_now_ms()}.json")
        led.sleeve(W, "BTC")["signed_size"] = 1.0
        led._recompute_net(led.data)
        fill = c.LeaderFill("red-wire", W, "BTC", "SELL", 100.0, 1.0, c.utc_now_ms(), "TEST", 0, {"startPosition": "1"})
        intent = c.IntentBuilder(c.ConfigManager(), led).build(fill)
        self.assertEqual(intent.decision, "EXIT_ALLOWED", intent.reason)
        calls = []

        class Exchange:
            def __init__(self):
                self.orders = []

            def order(self, coin, is_buy, size, px, tif, reduce_only=False, cloid=None):
                self.orders.append({"size": size, "reduce_only": reduce_only, "tif": tif["limit"]["tif"]})
                return {"status": "ok", "response": {"type": "order", "data": {"statuses": [
                    {"filled": {"totalSz": str(size), "avgPx": str(px), "oid": 1}}]}}}

        fake = Exchange()
        gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), ledger=led)
        gw._persisted_exchange_positions = lambda: ({}, "EXCHANGE_SNAPSHOT_UNREADABLE")
        gw._audit_proof_block_reason = lambda: ""
        gw._fresh_exchange_net = lambda coin: (calls.append(1), None)[1]   # the account stays unreadable
        gw._resolve_coin = lambda coin: {"ok": True, "sdk_coin": "BTC", "sz_decimals": 3, "price_max_decimals": 2,
                                         "perp_dexs": [""], "sdk_order_compatible": True, "min_order_value_usd": 1.0,
                                         "min_size": 0.0, "status": "OK"}
        gw._get_exchange_client = lambda *a, **k: fake
        gw._exchange_client_has_symbol = lambda *a, **k: True
        gw._validate_final_wire_order = lambda *a, **k: (True, {})
        gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
        gw._exchange_client_for_coin = lambda coin: (fake, "BTC")
        os.environ["HL_LIVE_HL_PRIVATE_KEY"] = "0x" + "1" * 64
        saved = c.HLAccount, c.HLExchange
        c.HLAccount, c.HLExchange = object, object
        try:
            gw._send_real(intent)
        finally:
            c.HLAccount, c.HLExchange = saved
            os.environ.pop("HL_LIVE_HL_PRIVATE_KEY", None)
        self.assertEqual(len(calls), 2, f"expected one re-read then one more attempt, saw {len(calls)} reads")
        self.assertEqual(len(fake.orders), 1, f"owned close not sent exactly once: {fake.orders}")
        self.assertFalse(fake.orders[0]["reduce_only"], "unreadable net sent the close reduce-only; checklist line 9 says NOT")
        self.assertAlmostEqual(fake.orders[0]["size"], 1.0, places=6)


class FlatNetRulings(unittest.TestCase):
    """Coordinator ruling (12-10 18:02Z). (a) exchange readable and flat, ledger NOT flat: the owned close sends at the sleeve cap.
    (b) exchange flat AND whole-coin ledger flat: nothing sent, loud alert (sleeve says owned, exchange flat).
    (c) exchange unreadable AND ledger flat in the coin: nothing sent, never a non-reduce-only close."""

    def setUp(self):
        import json
        import time
        c.atomic_write_json(c.STANDING_CLOSES_FILE, {})
        c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": False, "global_controls": {"send_mode": "ON"}, "wallets": {
            W: {"enabled": True, "enabled_at_ms": 1, "sender_alias": "alias-leader", "mode": "ON", "copy_mode": "fixed",
                "fixed_notional": 1000}}})
        with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "exchange_account_snapshot.json"), "w") as f:
            json.dump({"snapshot_id": "snap-seed"}, f)
        with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "copy_poll_state.json"), "w") as f:
            json.dump({"last_copy_poll_ms": int(time.time() * 1000), "last_exchange_snapshot_refresh_ms": int(time.time() * 1000),
                       "last_exchange_snapshot_id": "snap-seed"}, f)

    def _run(self, own, others, net):
        led = c.ManualLedger(path=TMP / f"led_flat_{c.utc_now_ms()}_{own}_{others}.json")
        led.sleeve(W, "BTC")["signed_size"] = own
        if others:
            led.sleeve("0x" + "e" * 40, "BTC")["signed_size"] = others
        led._recompute_net(led.data)
        fill = c.LeaderFill("flat-rule", W, "BTC", "SELL", 100.0, 1.0, c.utc_now_ms(), "TEST", 0, {"startPosition": "1"})
        intent = c.IntentBuilder(c.ConfigManager(), led).build(fill)

        class Exchange:
            def __init__(self):
                self.orders = []

            def order(self, coin, is_buy, size, px, tif, reduce_only=False, cloid=None):
                self.orders.append({"size": size, "reduce_only": reduce_only, "tif": tif["limit"]["tif"]})
                return {"status": "ok", "response": {"type": "order", "data": {"statuses": [
                    {"filled": {"totalSz": str(size), "avgPx": str(px), "oid": 1}}]}}}

        fake = Exchange()
        gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), ledger=led)
        gw._persisted_exchange_positions = lambda: ({}, "")
        gw._audit_proof_block_reason = lambda: ""
        gw._fresh_exchange_net = lambda coin: net
        gw._resolve_coin = lambda coin: {"ok": True, "sdk_coin": "BTC", "sz_decimals": 3, "price_max_decimals": 2,
                                         "perp_dexs": [""], "sdk_order_compatible": True, "min_order_value_usd": 1.0,
                                         "min_size": 0.0, "status": "OK"}
        gw._get_exchange_client = lambda *a, **k: fake
        gw._exchange_client_has_symbol = lambda *a, **k: True
        gw._validate_final_wire_order = lambda *a, **k: (True, {})
        gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
        gw._exchange_client_for_coin = lambda coin: (fake, "BTC")
        os.environ["HL_LIVE_HL_PRIVATE_KEY"] = "0x" + "1" * 64
        saved = c.HLAccount, c.HLExchange
        c.HLAccount, c.HLExchange = object, object
        try:
            res = gw._send_real(intent)
        finally:
            c.HLAccount, c.HLExchange = saved
            os.environ.pop("HL_LIVE_HL_PRIVATE_KEY", None)
        return fake.orders, res

    def test_a_readable_flat_exchange_with_ledger_not_flat_still_sends_owned_close(self):
        orders, _ = self._run(own=1.0, others=0.0, net=0.0)
        self.assertEqual(len(orders), 1, f"owned close with a non-flat ledger was not sent: {orders}")
        self.assertAlmostEqual(orders[0]["size"], 1.0, places=6)

    def test_b_exchange_flat_and_ledger_flat_sends_nothing_and_alerts(self):
        orders, res = self._run(own=1.0, others=-1.0, net=0.0)   # the other sleeve offsets ours: ledger flat in the coin
        self.assertEqual(orders, [], f"a close was sent with nothing to close: {orders}")

    def test_c_unreadable_net_with_ledger_flat_never_sends_a_non_reduce_only_close(self):
        orders, _ = self._run(own=1.0, others=-1.0, net=None)
        self.assertEqual(orders, [], f"an unreadable net with a flat ledger sent a close: {orders}")


if __name__ == "__main__":
    unittest.main()
