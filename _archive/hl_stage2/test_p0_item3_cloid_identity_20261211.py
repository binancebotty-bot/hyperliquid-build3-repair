#!/usr/bin/env python3
"""LANE 4 / P0-3 CLOID identity (Astra ENG-016, SET-001; commit 28b76b28).

INVARIANT: a resting order is the engine's ONLY when its client order id (cloid) matches.
Price, size and side alone are not proof: a foreign order can match all three (OID 777).
A null order id is never a resting order. The lookup must use the cloid of the physical
attempt that actually went out (an IOC-to-GTC fallback carries its own cloid). The engine's
own cloid books exactly once, after the exchange proves the order is ours.

Red tests:
(a) an ambiguous GTC returning a foreign OID with a different cloid is neither adopted
    into the resting registry nor later cancelled;
(b) a null OID is never treated as a resting order;
(c) the engine's own cloid books exactly once after proof, and the lookup uses the
    attempt's cloid (not a stale/intent default).

Run: HL_LIVE_ENV_FILE=/nonexistent python -u test_p0_item3_cloid_identity_20261211.py
"""

import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

# Every audit/state file this suite can touch goes to a throwaway folder, before core is imported
# (the module computes RESTING_ENTRY_ORDERS_FILE / SEND_ATTEMPTS_CSV from these env vars at import).
_TMP = Path(tempfile.mkdtemp(prefix="p0item3_cloid_"))
os.environ.setdefault("HL_LIVE_ENV_FILE", "/nonexistent")
os.environ["HL_LIVE_AUDIT_DIR"] = str(_TMP)
os.environ.setdefault("HL_LEADER_NETWORK", "testnet")
os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
os.environ.setdefault("HL_LIVE_WS_ENABLED", "0")
os.environ.setdefault("HL_LIVE_SCOPE_SWEEP_THREAD", "0")
os.environ.setdefault("HL_LIVE_PREWARM_SYMBOL_META", "0")
os.environ.setdefault("HL_LIVE_PREWARM_SDK_CLIENT", "0")
os.environ.setdefault("HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS", "0")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import HL_Live_Copy_Service_Core as core  # noqa: E402

_LEADER = "0x" + "b" * 40
_RESOLVED = {
    "ok": True,
    "sdk_coin": "BTC",
    "raw_coin": "BTC",
    "sz_decimals": 3,
    "price_max_decimals": 2,
    "perp_dexs": [""],
    "sdk_order_compatible": True,
    "min_order_value_usd": 10.0,
    "min_size": 0.001,
    "status": "OK",
}
_ENGINE_CLOID = "0x" + "c" * 32
_FOREIGN_CLOID = "0x" + "d" * 32


class _FakeXNet:
    """The follower's open-orders read, returned as the exchange would return it."""

    def __init__(self, orders):
        self.orders = orders

    def post_many(self, fetcher, reqs, url, timeout):
        return [{"ok": True, "data": self.orders}]


def _order(oid, cloid, coin="BTC", side="B", px="100.0", size="1.0"):
    return {
        "coin": coin,
        "side": side,
        "limitPx": px,
        "origSz": size,
        "sz": size,
        "oid": oid,
        "cloid": cloid,
    }


def _lookup(orders, cloid, want_side="BUY", px=100.0, size=1.0):
    gw = object.__new__(core.SenderGateway)
    with (
        unittest.mock.patch.object(core, "_XNET", _FakeXNet(orders)),
        unittest.mock.patch.object(core, "USER_WALLET", "0x" + "a" * 40),
    ):
        return gw.find_open_entry_order("BTC", "BTC", want_side, px, size, cloid=cloid)


class FindOpenEntryOrderIdentity(unittest.TestCase):
    """(a)/(b): the lookup itself must demand positive cloid identity and a real order id."""

    def test_a_foreign_oid_with_a_different_cloid_is_not_returned(self):
        # Astra 3aa3243c finding 3: same coin/side/price/size, OID 777, a different cloid.
        self.assertEqual(
            _lookup([_order("777", _FOREIGN_CLOID)], _ENGINE_CLOID),
            "",
            "a foreign order (oid 777, other cloid) was returned as the engine's own",
        )

    def test_b_null_oid_is_never_a_resting_order(self):
        for nul in (None, "None", ""):
            with self.subTest(oid=nul):
                self.assertEqual(
                    _lookup([_order(nul, _ENGINE_CLOID)], _ENGINE_CLOID),
                    "",
                    f"a null oid ({nul!r}) was treated as a resting order",
                )

    def test_c_engine_own_cloid_is_returned(self):
        # Positive control: identical price/size/side, but the cloid is the engine's.
        self.assertEqual(_lookup([_order("555", _ENGINE_CLOID)], _ENGINE_CLOID), "555")

    def test_a_missing_engine_cloid_is_not_adopted(self):
        self.assertEqual(
            _lookup([_order("888", None)], _ENGINE_CLOID),
            "",
            "an order with no cloid was adopted as the engine's",
        )


class _GatewayHarness:
    """A real SenderGateway driven down _send_real's missed-entry GTC path."""

    def __init__(self, name):
        led = core.ManualLedger(path=_TMP / ("ledger_%s.json" % name))
        self.gw = core.SenderGateway(core.ConfigManager(), core.AuditLogWriter(), led)
        self.gw._resolve_coin = lambda coin: dict(_RESOLVED)
        self.gw._get_exchange_client = lambda *a, **k: object()
        self.gw._exchange_client_has_symbol = lambda *a, **k: True
        self.gw._validate_final_wire_order = lambda *a, **k: (True, {})
        self.gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
        self.gw._pre_send_ownership_gate = lambda intent: (True, {})
        self.gw._fresh_exchange_net = lambda coin: 0.0
        self.gw.leader_reduced_since = lambda f: 0
        self.gw._reserve_exchange_order_slot = lambda paced=True: 0
        self.exchange = unittest.mock.Mock()
        self.exchange.cancel = unittest.mock.Mock(
            return_value={
                "status": "ok",
                "response": {"data": {"statuses": ["success"]}},
            }
        )
        self.gw._exchange_client_for_coin = lambda raw_coin: (self.exchange, "BTC")
        self.cloids_seen = []

    def install_place(self, attempt_cloid):
        """The physical GTC call went out with this attempt's cloid, then the read timed out."""

        def stub_place(
            exchange,
            sdk_coin,
            is_buy,
            size,
            px,
            tif,
            reduce_only,
            timing,
            started_key,
            cloid=None,
            **kw,
        ):
            timing["_physical_order_called"] = True
            timing["send_cloid"] = attempt_cloid
            raise TimeoutError("read timed out")

        self.gw._place_order = stub_place

    def install_lookup_recorder(self):
        real = self.gw.find_open_entry_order

        def record(*a, **k):
            self.cloids_seen.append(k.get("cloid"))
            return real(*a, **k)

        self.gw.find_open_entry_order = record

    def send(self, intent_id):
        fill = core.LeaderFill(
            "f-%s" % intent_id,
            _LEADER,
            "BTC",
            "BUY",
            100.0,
            1.0,
            core.utc_now_ms(),
            "TEST",
        )
        intent = core.Intent(
            intent_id,
            fill,
            "BUY",
            1.0,
            100.0,
            "LIVE",
            "fixed",
            "ENTRY_ALLOWED",
            "ENTRY",
            "s1",
            "",
            "LONG",
            1.0,
            1.0,
            False,
            False,
            core.utc_now_ms(),
            "lifecycle=ENTRY;",
        )
        orig = core.missed_entry_decision
        core.missed_entry_decision = lambda *a, **k: {
            "ok": True,
            "take": False,
            "desired_px": 100.0,
            "cap_px": 100.0,
            "reason": "forced rest",
            "mult": 1.0,
            "tolerance": 0.0,
            "stale": False,
        }
        patches = [
            unittest.mock.patch.dict(
                os.environ, {"HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64}
            ),
            unittest.mock.patch.object(
                core,
                "HLAccount",
                type("StubAccount", (), {"from_key": staticmethod(lambda k: object())}),
            ),
            unittest.mock.patch.object(core, "HLExchange", lambda *a, **k: object()),
            unittest.mock.patch.object(core, "HL_SDK_IMPORT_ERROR", None),
            unittest.mock.patch.object(core, "FOLLOWER_NETWORK", "testnet"),
            unittest.mock.patch.object(core, "follower_mid", lambda coin: 100.0),
            unittest.mock.patch.object(
                core, "follower_position_mark", lambda coin: 100.0
            ),
            unittest.mock.patch.object(core, "_XNET", _FakeXNet(self.orders)),
            unittest.mock.patch.object(core, "USER_WALLET", "0x" + "a" * 40),
        ]
        try:
            for pt in patches:
                pt.start()
            return self.gw._send_real(intent)
        finally:
            for pt in reversed(patches):
                pt.stop()
            core.missed_entry_decision = orig


class AmbiguousGtcForeignOrder(unittest.TestCase):
    """(a): an ambiguous GTC must not adopt or cancel a foreign order that shares price/size/side."""

    def test_foreign_order_is_neither_adopted_nor_cancelled(self):
        h = _GatewayHarness("foreign")
        h.orders = [_order("777", _FOREIGN_CLOID)]
        h.install_place(_ENGINE_CLOID)
        h.install_lookup_recorder()
        ok, status, res = h.send("gtc-foreign")

        self.assertFalse(ok)
        self.assertNotEqual(
            res.get("oid"),
            "777",
            f"a foreign OID 777 (different cloid) was booked as the send's order: {res.get('oid')!r}",
        )
        self.assertNotIn(
            "777",
            h.gw._resting_entries,
            "a foreign order (oid 777, other cloid) was adopted into the resting registry",
        )
        self.assertEqual(
            h.gw.resting_entries(),
            [],
            "a foreign order was recorded as an engine resting order",
        )

        # A later leader reduce must not cancel an order the engine never proved it placed.
        reduce_fill = core.LeaderFill(
            "f-reduce",
            _LEADER,
            "BTC",
            "SELL",
            100.0,
            1.0,
            core.utc_now_ms() + 1,
            "TEST",
        )
        withdrawn = h.gw.cancel_resting_entries_against(reduce_fill)
        self.assertEqual(
            withdrawn, [], "a foreign order was cancelled as if it were the engine's"
        )
        self.assertFalse(
            h.exchange.cancel.called,
            f"a foreign order was cancelled on the exchange: {h.exchange.cancel.call_args_list}",
        )


class OwnCloidBooksOnce(unittest.TestCase):
    """(c): after proof, the engine's own cloid books exactly once."""

    def test_own_order_among_ambiguous_orders_books_once(self):
        h = _GatewayHarness("own")
        # The foreign order is listed first: a lookup that ignores the cloid would pick it.
        h.orders = [_order("777", _FOREIGN_CLOID), _order("555", _ENGINE_CLOID)]
        h.install_place(_ENGINE_CLOID)
        h.install_lookup_recorder()
        ok, status, res = h.send("gtc-own")

        self.assertTrue(
            ok, f"the engine's own resting order was not recognised (status={status!r})"
        )
        self.assertEqual(res.get("oid"), "555")
        self.assertEqual(
            h.cloids_seen,
            [_ENGINE_CLOID],
            f"the lookup used {h.cloids_seen}, not the engine's attempt cloid {_ENGINE_CLOID}",
        )
        rows = h.gw.resting_entries()
        self.assertEqual(
            len(rows), 1, f"the engine's own order did not book exactly once: {rows}"
        )
        self.assertEqual(str(rows[0].get("oid")), "555")
        self.assertEqual(str(rows[0].get("cloid")), _ENGINE_CLOID)
        self.assertNotIn(
            "777", h.gw._resting_entries, "the foreign order was also booked"
        )

        # A second entry for the same leader/coin/side must not add a second resting order.
        ok2, status2, res2 = h.send("gtc-own-again")
        self.assertFalse(ok2)
        self.assertEqual(
            status2,
            "SEND_NOT_ATTEMPTED_MISSED_ENTRY_ALREADY_RESTING",
            f"a second entry was not blocked by the proven resting order: {status2!r}",
        )
        self.assertEqual(
            len(h.gw.resting_entries()),
            1,
            "the engine's own order booked more than once",
        )


class LookupUsesAttemptCloid(unittest.TestCase):
    """(c): the lookup must use the cloid of the physical attempt that went out, not a stale default."""

    def test_lookup_uses_the_cloid_of_the_attempt_that_went_out(self):
        h = _GatewayHarness("attempt")
        intent_cloid = core.generate_cloid("gtc-attempt")
        attempt_cloid = "0x" + "e" * 32
        self.assertNotEqual(intent_cloid, attempt_cloid)
        h.orders = (
            []
        )  # the attempt is not resting: the lookup only has to carry the right identity
        h.install_place(attempt_cloid)
        h.install_lookup_recorder()
        h.send("gtc-attempt")
        self.assertEqual(
            h.cloids_seen,
            [attempt_cloid],
            f"the lookup used {h.cloids_seen}, not the cloid of the attempt that went out {attempt_cloid}",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
