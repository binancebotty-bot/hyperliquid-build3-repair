#!/usr/bin/env python3
"""Review finding (12-10, HIGH): the tolerance-rest duplicate check returned TOLERANCE_REST_ALREADY_ACTIVE for any existing
standing rest, without comparing its size with what the sleeve still owns. A smaller rest left part of a close unsent.

Closes are sacred. A standing rest that covers the owned remainder keeps the duplicate refusal. A smaller rest is withdrawn
and the close is requeued (held, re-offered, never dropped and never sent beside the old rest). No new order is placed.

Run: python test_standing_close_undersized_red_20261210.py   # no network, no orders
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = Path(tempfile.mkdtemp(prefix="standing_undersized_"))
os.environ.update({"HL_LIVE_LIQ_PARITY": "0", "HL_LIVE_AUDIT_DIR": str(TMP), "HL_LEADER_NETWORK": "mainnet",
                   "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_ENV_FILE": str(TMP / "none.env"),
                   "HL_LIVE_SCOPE_SWEEP_THREAD": "0", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0"})
import requests  # noqa: E402
import _harness_dex_list  # noqa: F401,E402  (no network to perpDexs)
import HL_Live_Copy_Service_Core as c  # noqa: E402

FOLLOWER = "0x" + "c" * 40
LEADER = "0x" + "d" * 40


def offline(*_a, **_k):
    raise RuntimeError("offline test: no network")


requests.post = offline
c.requests.post = offline
c.USER_WALLET = FOLLOWER
c.MIDS_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else {"BTC": "97.0"}
c.LEADER_MIDS_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else {"BTC": "100.0"}
c._FOLLOWER_MIDS.update(px={}, ms=0)
c._LEADER_MIDS.update(px={}, ms=0)
RESOLVED = {"ok": True, "sdk_coin": "BTC", "sz_decimals": 3, "price_max_decimals": 2, "perp_dexs": [""],
            "sdk_order_compatible": True, "min_order_value_usd": 1.0, "min_size": 0.0, "status": "OK"}
GTC_REST = {"status": "ok", "response": {"type": "order", "data": {"statuses": [{"resting": {"oid": 5151}}]}}}
CANCEL_OK = {"status": "ok", "response": {"type": "cancel", "data": {"statuses": ["success"]}}}


class FakeExchange:
    def __init__(self):
        self.calls, self.cancels = [], []

    def order(self, coin, is_buy, size, px, tif, reduce_only=False, cloid=None):
        self.calls.append({"px": px, "tif": tif["limit"]["tif"], "size": size})
        return GTC_REST

    def cancel(self, coin, oid):
        self.cancels.append((coin, str(oid)))
        return CANCEL_OK


class StandingCloseSizeIsChecked(unittest.TestCase):
    def setUp(self):
        c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": False, "global_controls": {
            "send_mode": "ON", "max_close_adverse_diff_pct": 0.2}, "wallets": {
            LEADER: {"enabled": True, "enabled_at_ms": 1, "sender_alias": "alias-leader", "mode": "ON",
                     "copy_mode": "fixed", "fixed_notional": 1000}}})
        with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "exchange_account_snapshot.json"), "w") as f:
            json.dump({"snapshot_id": "snap-seed"}, f)
        with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "copy_poll_state.json"), "w") as f:
            json.dump({"last_copy_poll_ms": int(time.time() * 1000), "last_exchange_snapshot_refresh_ms": int(time.time() * 1000),
                       "last_exchange_snapshot_id": "snap-seed"}, f)

    def _close_intent(self, owned):
        led = c.ManualLedger(path=TMP / f"led_{owned}_{time.time_ns()}.json")
        sleeve = led.sleeve(LEADER, "BTC")
        sleeve["signed_size"] = owned
        sleeve["avg_entry_px"] = 120.0            # not profitable at mid 97 for a long close: outside tolerance -> rest
        led._recompute_net(led.data)
        fill = c.LeaderFill("close-red", LEADER, "BTC", "SELL", 100.0, owned, c.utc_now_ms(), "TEST", 0, {})
        intent = c.IntentBuilder(c.ConfigManager(), led).build(fill)
        return intent

    def _gateway(self, fake):
        gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), ledger=c.ManualLedger(path=TMP / "gw.json"))
        gw._resolve_coin = lambda coin: dict(RESOLVED)
        gw._get_exchange_client = lambda *a, **k: fake
        gw._exchange_client_has_symbol = lambda *a, **k: True
        gw._validate_final_wire_order = lambda *a, **k: (True, {})
        gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
        gw._exchange_client_for_coin = lambda coin: (fake, "BTC")
        return gw

    def _send(self, intent, standing_size):
        fake = FakeExchange()
        gw = self._gateway(fake)
        gw._standing_closes[intent.sleeve_id] = {
            "oid": "777", "coin": "BTC", "sdk_coin": "BTC", "size": standing_size, "side": "SELL",
            "intent_id": "old-rest", "leader_fill_id": "old", "position_id": "", "limit_px": 100.0, "sz_dec": 3,
            "placed_ms": c.utc_now_ms(), "reduce_only": True, "sleeve_signed": 1.0, "wallet": LEADER,
            "led_net": 1.0, "sleeve_tol": 0.0}
        os.environ["HL_LIVE_HL_PRIVATE_KEY"] = "0x" + "1" * 64
        saved = c.HLAccount, c.HLExchange
        c.HLAccount, c.HLExchange = object, object
        try:
            ok, status, res = gw._send_real(intent)
        finally:
            c.HLAccount, c.HLExchange = saved
            os.environ.pop("HL_LIVE_HL_PRIVATE_KEY", None)
        return ok, status, fake, gw

    def test_undersized_rest_is_withdrawn_and_close_requeued_not_sent_beside_it(self):
        intent = self._close_intent(1.0)
        self.assertEqual(intent.decision, "EXIT_ALLOWED", intent.reason)
        ok, status, fake, gw = self._send(intent, standing_size=0.4)   # owns 1.0, rest covers only 0.4
        self.assertFalse(ok)
        self.assertEqual(fake.calls, [], "a new close was placed beside an undersized standing rest")
        self.assertEqual(fake.cancels, [("BTC", "777")], "the undersized rest was not withdrawn")
        self.assertEqual(status, c.CLOSE_REQUEUE_UNDERSIZED_STATUS, "close was not requeued for retry")
        self.assertNotEqual(status, "SEND_NOT_ATTEMPTED_AUDIT_WRITE_FAILED", "requeue must not feed the audit-outage counter")

    def test_covering_rest_still_refuses_the_duplicate(self):
        intent = self._close_intent(1.0)
        ok, status, fake, gw = self._send(intent, standing_size=1.0)   # covers the owned remainder
        self.assertFalse(ok)
        self.assertEqual(status, "TOLERANCE_REST_ALREADY_ACTIVE")
        self.assertEqual(fake.calls, [])
        self.assertEqual(fake.cancels, [])


    def test_failed_withdraw_keeps_close_pending_and_never_reports_requeue(self):
        # F2 (coordinator review 12-10): if the cancel of the undersized rest fails, the rest is still live. The close must stay
        # pending with an alert, and must not be reported as a requeue (which would be a silent success).
        class FailingCancel(FakeExchange):
            def cancel(self, coin, oid):
                self.cancels.append((coin, str(oid)))
                return {"status": "err", "response": "cancel refused"}
        intent = self._close_intent(1.0)
        fake = FailingCancel()
        gw = self._gateway(fake)
        gw._standing_closes[intent.sleeve_id] = {
            "oid": "777", "coin": "BTC", "sdk_coin": "BTC", "size": 0.4, "side": "SELL",
            "intent_id": "old-rest", "leader_fill_id": "old", "position_id": "", "limit_px": 100.0, "sz_dec": 3,
            "placed_ms": c.utc_now_ms(), "reduce_only": True, "sleeve_signed": 1.0, "wallet": LEADER,
            "led_net": 1.0, "sleeve_tol": 0.0}
        os.environ["HL_LIVE_HL_PRIVATE_KEY"] = "0x" + "1" * 64
        saved = c.HLAccount, c.HLExchange
        c.HLAccount, c.HLExchange = object, object
        try:
            ok, status, res = gw._send_real(intent)
        finally:
            c.HLAccount, c.HLExchange = saved
            os.environ.pop("HL_LIVE_HL_PRIVATE_KEY", None)
        self.assertFalse(ok)
        self.assertEqual(fake.calls, [], "a new close was placed while the undersized rest could not be cancelled")
        self.assertNotEqual(status, c.CLOSE_REQUEUE_UNDERSIZED_STATUS, "a failed cancel was reported as a requeue")
        self.assertIn(intent.sleeve_id, gw._standing_closes, "the undersized rest left the registry though the cancel failed")

if __name__ == "__main__":
    unittest.main()
