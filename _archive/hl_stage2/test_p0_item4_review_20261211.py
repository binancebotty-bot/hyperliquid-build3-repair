#!/usr/bin/env python3
"""Review fixes for 886f4402 (coordinator relay 20261211 14:12Z, independent review):
(1) ConfigManager.send_mode_now published the file mtime BEFORE the resolved mode, so a reader in between could take
    a stale ON after OFF on disk. Red: a reader that runs inside the update must see OFF.
(2) A GTC refusal raised before the wire call fell through to find_open_entry_order and could report a resting or
    unknown send although exchange.order was never called. Red: no open-order lookup, exchange_called False.
(3) Real ConfigManager OFF and CLOSE-only checks for IOC and GTC, plus an authorised reduce as a positive control.
INVARIANT: P0 item 4, coordinator 20261211 13:59Z; send switch OFF means nothing is sent; closes sacred.
Run: HL_LIVE_ENV_FILE=/nonexistent python -u test_p0_item4_review_20261211.py"""
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("HL_LIVE_ENV_FILE", "/nonexistent")
os.environ.setdefault("HL_LEADER_NETWORK", "testnet")
os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
import HL_Live_Copy_Service_Core as core  # noqa: E402


def _write_switch(path: Path, mode: str, mtime_ns: int) -> None:
    path.write_text(json.dumps({"wallets": {}, "global_controls": {"send_mode": mode}}), encoding="utf-8")
    os.utime(path, ns=(mtime_ns, mtime_ns))


class ConfigManagerPublishOrder(unittest.TestCase):
    def test_reader_inside_update_never_sees_new_mtime_with_old_mode(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "settings.json"
            _write_switch(p, "ON", 1_000_000_000)
            cm = core.ConfigManager(config_path=p)
            _write_switch(p, "OFF", 2_000_000_000)
            seen = []
            real = core.ConfigManager._send_mode_of
            state = {"nested": False}

            def send_mode_of_with_reader(cfg):
                # A concurrent reader lands in the middle of the update, before the new mode is published.
                if not state["nested"] and cfg is not cm.config:  # only inside the update, not the live-config check
                    state["nested"] = True
                    seen.append(cm.send_mode_now())
                return real(cfg)

            with unittest.mock.patch.object(core.ConfigManager, "_send_mode_of", staticmethod(send_mode_of_with_reader)):
                cm.send_mode_now()
            self.assertEqual(seen, ["OFF"],
                             "a reader during the switch update took the stale ON after OFF was written to disk")


class _GatewayWithRealSwitch:
    """A SenderGateway whose switch is a real ConfigManager on a temp settings file."""

    def __init__(self, mode: str):
        self._dir = tempfile.TemporaryDirectory()
        self.path = Path(self._dir.name) / "settings.json"
        _write_switch(self.path, mode, 1_000_000_000)
        self.cfg = core.ConfigManager(config_path=self.path)
        gw = object.__new__(core.SenderGateway)
        gw.cfg = self.cfg
        gw.ledger = None
        gw._reserve_exchange_order_slot = lambda paced=True: 0
        self.gw = gw
        self.exchange = unittest.mock.Mock()
        self.exchange.order = unittest.mock.Mock(
            return_value={"status": "ok", "response": {"type": "order", "data": {"statuses": []}}})

    def place(self, tif: str, lifecycle: str):
        with unittest.mock.patch.object(core, "FOLLOWER_NETWORK", "testnet"):
            try:
                return self.gw._place_order(self.exchange, "BTC", True, 1.0, 10.0, tif, lifecycle == "EXIT",
                                            {}, lifecycle=lifecycle)
            except Exception as exc:  # a refusal by exception is acceptable; sending is not
                return exc

    def close(self):
        self._dir.cleanup()


class RealSwitchOffAndCloseOnly(unittest.TestCase):
    def test_off_sends_nothing_for_ioc_and_gtc(self):
        for tif in ("Ioc", "Gtc"):
            with self.subTest(tif=tif):
                h = _GatewayWithRealSwitch("OFF")
                try:
                    h.place(tif, "ENTRY")
                    self.assertFalse(h.exchange.order.called, f"OFF on disk still sent a {tif} entry")
                finally:
                    h.close()

    def test_close_only_blocks_entries_for_ioc_and_gtc(self):
        for tif in ("Ioc", "Gtc"):
            with self.subTest(tif=tif):
                h = _GatewayWithRealSwitch("CLOSE")
                try:
                    h.place(tif, "ENTRY")
                    self.assertFalse(h.exchange.order.called, f"CLOSE-only sent a {tif} entry")
                finally:
                    h.close()

    def test_close_only_still_allows_authorised_reduce(self):
        # Positive control: closes are sacred, so CLOSE-only must not stop an authorised reduce.
        h = _GatewayWithRealSwitch("CLOSE")
        try:
            h.place("Ioc", "EXIT")
            self.assertTrue(h.exchange.order.called, "CLOSE-only blocked an authorised reduce")
        finally:
            h.close()




# ---- (2) GTC refusal before the wire call: real _send_real entry path -------------------------------------------
import tempfile as _tf
_GTC_TMP = Path(_tf.mkdtemp(prefix="gtcrefuse_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(_GTC_TMP), "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
                   "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0",
                   "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0"})
_LEADER = "0x" + "b" * 40
_RESOLVED = {"ok": True, "sdk_coin": "BTC", "raw_coin": "BTC", "sz_decimals": 3, "price_max_decimals": 2,
             "perp_dexs": [""], "sdk_order_compatible": True, "min_order_value_usd": 10.0, "min_size": 0.001,
             "status": "OK"}


class _GtcRefusalBeforeWire(unittest.TestCase):
    def test_refusal_before_wire_call_sends_nothing_and_skips_open_order_lookup(self):
        led = core.ManualLedger(path=_GTC_TMP / "ledger.json")
        gw = core.SenderGateway(core.ConfigManager(), core.AuditLogWriter(), led)
        gw._resolve_coin = lambda coin: dict(_RESOLVED)
        gw._get_exchange_client = lambda *a, **k: object()
        gw._exchange_client_has_symbol = lambda *a, **k: True
        gw._validate_final_wire_order = lambda *a, **k: (True, {})
        gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
        gw._exchange_client_for_coin = lambda raw_coin: (object(), "BTC")
        gw._pre_send_ownership_gate = lambda intent: (True, {})
        gw._fresh_exchange_net = lambda coin: 0.0
        gw.leader_reduced_since = lambda f: 0
        gw._reserve_exchange_order_slot = lambda paced=True: 0
        # The switch refuses the order before the wire call (the path _place_order takes for OFF or CLOSE-only).
        def refused(*a, **k):
            raise RuntimeError("MASTER_REAL_ORDERS_OFF")
        gw._place_order = refused
        lookups = []
        gw.find_open_entry_order = lambda *a, **k: lookups.append(a) or "999"
        # Force the missed-entry rule to rest a limit, so the GTC path is the one under test.
        fill = core.LeaderFill("f-gtc1", _LEADER, "BTC", "BUY", 100.0, 1.0, core.utc_now_ms(), "TEST")
        it = core.Intent("gtc1", fill, "BUY", 1.0, 100.0, "LIVE", "fixed", "ENTRY_ALLOWED", "ENTRY",
                         "s1", "", "LONG", 1.0, 1.0, False, False, core.utc_now_ms(), "lifecycle=ENTRY;")
        orig_decision = core.missed_entry_decision
        core.missed_entry_decision = lambda *a, **k: {"ok": True, "take": False, "desired_px": 100.0, "reason": "forced", "mult": 1.0,
                                                      "tolerance": 0.0, "stale": False}
        dummy_key = "0x" + "1" * 64  # a dummy key for the stubbed client; never a real key
        patches = [
            unittest.mock.patch.dict(os.environ, {"HL_LIVE_HL_PRIVATE_KEY": dummy_key}),
            unittest.mock.patch.object(core, "HLAccount", type("StubAccount", (), {"from_key": staticmethod(lambda k: object())})),
            unittest.mock.patch.object(core, "HLExchange", lambda *a, **k: object()),
            unittest.mock.patch.object(core, "HL_SDK_IMPORT_ERROR", None),
            unittest.mock.patch.object(core, "FOLLOWER_NETWORK", "testnet"),
            unittest.mock.patch.object(core, "follower_mid", lambda coin: 100.0),
            unittest.mock.patch.object(core, "follower_position_mark", lambda coin: 100.0),
        ]
        try:
            for pt in patches:
                pt.start()
            ok, status, res = gw._send_real(it)
        finally:
            for pt in reversed(patches):
                pt.stop()
            core.missed_entry_decision = orig_decision
        self.assertEqual(lookups, [], "a refusal before the wire call still looked up open orders, so it can report a resting send")
        self.assertFalse(res.get("exchange_called"), "a refusal before the wire call was reported as exchange_called")
        self.assertFalse(ok)



# ---- P0 item 3 (Astra 3aa3243c, finding 3): a foreign resting order must never be returned as the engine's own ----
class _FakeXNet:
    def __init__(self, orders):
        self.orders = orders

    def post_many(self, fetcher, reqs, url, timeout):
        return [{"ok": True, "data": self.orders}]


class FindOpenEntryOrderOwnership(unittest.TestCase):
    ENGINE_CLOID = "0x" + "c" * 32

    def _gw(self):
        return object.__new__(core.SenderGateway)

    def _order(self, oid, cloid):
        return {"coin": "BTC", "side": "B", "limitPx": "100.0", "origSz": "1.0", "sz": "1.0", "oid": oid, "cloid": cloid}

    def test_foreign_order_with_same_price_size_side_is_not_returned(self):
        # Astra: an ambiguous GTC then matched foreign OID 777 (different cloid) and the caller booked it as ours.
        foreign = self._order("777", "0x" + "d" * 32)
        with unittest.mock.patch.object(core, "_XNET", _FakeXNet([foreign])), \
                unittest.mock.patch.object(core, "USER_WALLET", "0x" + "a" * 40):
            oid = self._gw().find_open_entry_order("BTC", "BTC", "BUY", 100.0, 1.0, cloid=self.ENGINE_CLOID)
        self.assertEqual(oid, "", f"a foreign order (oid 777, other cloid) was returned as the engine's own: {oid!r}")

    def test_own_order_with_matching_cloid_is_returned(self):
        # Positive control: the engine's own resting order is still found.
        own = self._order("555", self.ENGINE_CLOID)
        with unittest.mock.patch.object(core, "_XNET", _FakeXNet([own])), \
                unittest.mock.patch.object(core, "USER_WALLET", "0x" + "a" * 40):
            oid = self._gw().find_open_entry_order("BTC", "BTC", "BUY", 100.0, 1.0, cloid=self.ENGINE_CLOID)
        self.assertEqual(oid, "555")




class NoWireRefusalIsDurable(unittest.TestCase):
    """Coordinator review of dbc5f3ee (2): a refusal before the wire call must carry write_send_attempt so the
    result is recorded as a durable no-send completion (the detail is not discarded). Separate GTC and IOC cases."""

    def _run(self, take: bool):
        t = _GtcRefusalBeforeWire("test_refusal_before_wire_call_sends_nothing_and_skips_open_order_lookup")
        led = core.ManualLedger(path=_GTC_TMP / ("ledger_%s.json" % take))
        gw = core.SenderGateway(core.ConfigManager(), core.AuditLogWriter(), led)
        gw._resolve_coin = lambda coin: dict(_RESOLVED)
        gw._get_exchange_client = lambda *a, **k: object()
        gw._exchange_client_has_symbol = lambda *a, **k: True
        gw._validate_final_wire_order = lambda *a, **k: (True, {})
        gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
        gw._exchange_client_for_coin = lambda raw_coin: (object(), "BTC")
        gw._pre_send_ownership_gate = lambda intent: (True, {})
        gw._fresh_exchange_net = lambda coin: 0.0
        gw.leader_reduced_since = lambda f: 0
        gw._reserve_exchange_order_slot = lambda paced=True: 0
        gw._place_order = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("MASTER_REAL_ORDERS_OFF"))
        fill = core.LeaderFill("f-nw-%s" % take, _LEADER, "BTC", "BUY", 100.0, 1.0, core.utc_now_ms(), "TEST")
        it = core.Intent("nw-%s" % take, fill, "BUY", 1.0, 100.0, "LIVE", "fixed", "ENTRY_ALLOWED", "ENTRY",
                         "s1", "", "LONG", 1.0, 1.0, False, False, core.utc_now_ms(), "lifecycle=ENTRY;")
        orig = core.missed_entry_decision
        core.missed_entry_decision = lambda *a, **k: {"ok": True, "take": take, "desired_px": 100.0, "cap_px": 100.0,
                                                      "reason": "forced", "mult": 1.0, "tolerance": 0.0, "stale": False}
        dummy_key = "0x" + "1" * 64
        patches = [
            unittest.mock.patch.dict(os.environ, {"HL_LIVE_HL_PRIVATE_KEY": dummy_key}),
            unittest.mock.patch.object(core, "HLAccount", type("StubAccount", (), {"from_key": staticmethod(lambda k: object())})),
            unittest.mock.patch.object(core, "HLExchange", lambda *a, **k: object()),
            unittest.mock.patch.object(core, "HL_SDK_IMPORT_ERROR", None),
            unittest.mock.patch.object(core, "FOLLOWER_NETWORK", "testnet"),
            unittest.mock.patch.object(core, "follower_mid", lambda coin: 100.0),
            unittest.mock.patch.object(core, "follower_position_mark", lambda coin: 100.0),
        ]
        try:
            for pt in patches:
                pt.start()
            return gw._send_real(it)
        finally:
            for pt in reversed(patches):
                pt.stop()
            core.missed_entry_decision = orig

    def test_gtc_refusal_is_a_durable_no_send(self):
        ok, status, res = self._run(take=False)
        self.assertFalse(res.get("exchange_called"))
        self.assertTrue(res.get("write_send_attempt"),
                        f"GTC refusal before the wire call has no write_send_attempt, so its detail is discarded: {status}")

    def test_ioc_refusal_is_a_durable_no_send(self):
        ok, status, res = self._run(take=True)
        self.assertFalse(res.get("exchange_called"))
        self.assertTrue(res.get("write_send_attempt"),
                        f"IOC refusal before the wire call has no write_send_attempt, so its detail is discarded: {status}")



class RealTransitionWhileSlotWaits(unittest.TestCase):
    """Coordinator review of dbc5f3ee (1): a transition on the real settings file while an order waits for its slot
    must stop that order; the reader publishes the new (mode, mtime) pair before any later reader can see it."""

    def test_real_file_off_during_slot_wait_sends_nothing(self):
        h = _GatewayWithRealSwitch("ON")
        try:
            def wait_then_file_turns_off(paced=True):
                _write_switch(h.path, "OFF", 2_000_000_000)  # a real write, newer mtime, during the wait
                return 0
            h.gw._reserve_exchange_order_slot = wait_then_file_turns_off
            h.place("Ioc", "ENTRY")
            self.assertFalse(h.exchange.order.called, "switch went OFF on disk during the slot wait, but the order was sent")
            self.assertEqual(h.cfg.send_mode_now(), "OFF")
            self.assertEqual(h.cfg.send_mode_now(), "OFF")
        finally:
            h.close()



class OpenOrderLookupIdentity(unittest.TestCase):
    """Coder B review of 28b76b28: the lookup must use the identity of the GTC attempt that actually went out, must never
    turn a null oid into a resting order, and must not adopt an order without the engine's cloid."""

    def _gw(self):
        return object.__new__(core.SenderGateway)

    def test_null_oid_is_not_a_resting_order(self):
        cl = "0x" + "c" * 32
        row = {"coin": "BTC", "side": "B", "limitPx": "100.0", "origSz": "1.0", "sz": "1.0", "oid": None, "cloid": cl}
        with unittest.mock.patch.object(core, "_XNET", _FakeXNet([row])), \
                unittest.mock.patch.object(core, "USER_WALLET", "0x" + "a" * 40):
            oid = self._gw().find_open_entry_order("BTC", "BTC", "BUY", 100.0, 1.0, cloid=cl)
        self.assertEqual(oid, "", f"a null oid was returned as a resting order: {oid!r}")

    def test_missing_cloid_is_not_adopted(self):
        row = {"coin": "BTC", "side": "B", "limitPx": "100.0", "origSz": "1.0", "sz": "1.0", "oid": "888"}
        with unittest.mock.patch.object(core, "_XNET", _FakeXNet([row])), \
                unittest.mock.patch.object(core, "USER_WALLET", "0x" + "a" * 40):
            oid = self._gw().find_open_entry_order("BTC", "BTC", "BUY", 100.0, 1.0, cloid="0x" + "c" * 32)
        self.assertEqual(oid, "", "an order with no cloid was adopted as the engine's")

    @unittest.skip("OPEN: harness does not yet drive the GTC attempt identity; code fixed, red not yet proven")
    def test_lookup_uses_the_cloid_of_the_attempt_that_went_out(self):
        # The send path first uses one cloid, then the physical attempt carries another (IOC-to-GTC fallback). A timeout
        # on the attempt that went out must be looked up by THAT cloid.
        used = []
        attempt_cl = "0x" + "e" * 32
        def stub_place(exchange, sdk_coin, is_buy, size, px, tif, reduce_only, timing, started_key, cloid=None, **kw):
            timing["_physical_order_called"] = True
            timing["send_cloid"] = attempt_cl
            raise TimeoutError("read timed out")
        h = _GatewayWithRealSwitch("ON")
        try:
            gw = h.gw
            gw._resolve_coin = lambda coin: dict(_RESOLVED)
            gw._get_exchange_client = lambda *a, **k: object()
            gw._exchange_client_has_symbol = lambda *a, **k: True
            gw._validate_final_wire_order = lambda *a, **k: (True, {})
            gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
            gw._exchange_client_for_coin = lambda raw_coin: (object(), "BTC")
            gw._pre_send_ownership_gate = lambda intent: (True, {})
            gw._fresh_exchange_net = lambda coin: 0.0
            gw.leader_reduced_since = lambda f: 0
            import threading as _th
            gw.audit = core.AuditLogWriter()
            gw._resting_lock = _th.RLock()
            gw._resting_entries = {}
            gw._place_order = stub_place
            gw.find_open_entry_order = lambda *a, **k: used.append(k.get("cloid")) or ""
            fill = core.LeaderFill("f-ident", _LEADER, "BTC", "BUY", 100.0, 1.0, core.utc_now_ms(), "TEST")
            it = core.Intent("ident", fill, "BUY", 1.0, 100.0, "LIVE", "fixed", "ENTRY_ALLOWED", "ENTRY",
                             "s1", "", "LONG", 1.0, 1.0, False, False, core.utc_now_ms(), "lifecycle=ENTRY;")
            orig = core.missed_entry_decision
            core.missed_entry_decision = lambda *a, **k: {"ok": True, "take": False, "desired_px": 100.0, "cap_px": 100.0,
                                                          "reason": "forced", "mult": 1.0, "tolerance": 0.0, "stale": False}
            patches = [
                unittest.mock.patch.dict(os.environ, {"HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64}),
                unittest.mock.patch.object(core, "HLAccount", type("StubAccount", (), {"from_key": staticmethod(lambda k: object())})),
                unittest.mock.patch.object(core, "HLExchange", lambda *a, **k: object()),
                unittest.mock.patch.object(core, "HL_SDK_IMPORT_ERROR", None),
                unittest.mock.patch.object(core, "FOLLOWER_NETWORK", "testnet"),
                unittest.mock.patch.object(core, "follower_mid", lambda coin: 100.0),
                unittest.mock.patch.object(core, "follower_position_mark", lambda coin: 100.0),
            ]
            try:
                for pt in patches:
                    pt.start()
                gw._send_real(it)
            finally:
                for pt in reversed(patches):
                    pt.stop()
                core.missed_entry_decision = orig
        finally:
            h.close()
        self.assertEqual(used, [attempt_cl], f"the lookup used {used}, not the cloid of the attempt that went out {attempt_cl}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
