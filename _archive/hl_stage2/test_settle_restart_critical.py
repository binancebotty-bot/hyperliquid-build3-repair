"""Restart-critical settlement invariants for close reservations."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="settle_restart_critical_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(TMP),
    "HL_LIVE_ENV_FILE": str(TMP / "missing.env"),
    "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_WS_ENABLED": "0",
    "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
})
os.environ.setdefault("HL_LIVE_CONFIG_FILE", str(TMP / "live-config.json"))
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as c  # noqa: E402


def _send_with_status(ledger, status, result):
    intent_id = "intent-1"
    assert ledger.reserve_close("wallet|BTC", intent_id, 1.0, 1.0) == 1.0
    owner = SimpleNamespace(ledger=ledger)
    send = lambda *_args: (True, status, result)
    wrapped = c._settles_close_reservation(send)
    wrapped(owner, SimpleNamespace(intent_id=intent_id))
    return ledger


class _Exchange:
    def __init__(self, response):
        self.response = response

    def order(self, *_args, **_kwargs):
        return self.response


def _real_sender(monkeypatch, ledger, response):
    class _Cfg:
        global_controls = {}

        @staticmethod
        def marketable_bps(): return 50
        @staticmethod
        def max_close_adverse_diff_pct(): return 0
        @staticmethod
        def min_notional(): return 0
        @staticmethod
        def send_mode_now(): return "ON"

    gateway = object.__new__(c.SenderGateway)
    gateway.cfg = _Cfg()
    gateway.audit = SimpleNamespace(append_reconciliation=lambda *_a, **_k: None)
    gateway.ledger = ledger
    gateway.owed = SimpleNamespace(add=lambda *_a, **_k: None)
    gateway.pending_close = SimpleNamespace()
    gateway._exchange_order_lock = __import__("threading").Lock()
    gateway._last_exchange_order_ms = 0
    gateway.sender_key_invalid = ""
    gateway._resolve_coin = lambda _coin: {
        "ok": True, "sdk_coin": "BTC", "sz_decimals": 3, "price_max_decimals": 2,
        "perp_dexs": None, "min_order_value_usd": 0, "min_size": 0,
    }
    gateway._get_exchange_client = lambda *_a: _Exchange(response)
    gateway._exchange_client_has_symbol = lambda *_a: True
    gateway._pre_exchange_asset_safety = lambda *_a: (True, {})
    gateway._validate_final_wire_order = lambda *_a: (True, {})
    gateway._begin_pending_send = lambda *_a: "attempt"
    gateway._withdraw_standing_close = lambda _e, _i, size, *_a: (size, None)
    gateway._ensure_margin_mode = lambda *_a: None
    gateway._effective_symbol_min_notional = lambda *_a: 0
    gateway._close_wire_plan = lambda _i, size, *_a: (False, size, "")
    gateway._merge_pending_close = lambda _i, size, *_a: (size, 0.0)
    gateway._exit_min_notional_uplift = lambda _i, size, *_a: size
    monkeypatch.setattr(c, "follower_mid", lambda _coin: 100.0)
    monkeypatch.setattr(c, "HLAccount", object)
    monkeypatch.setattr(c, "HLExchange", object)
    monkeypatch.setenv("HL_LIVE_HL_PRIVATE_KEY", "test-only-not-a-key")
    monkeypatch.setenv("HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS", "0")
    intent = SimpleNamespace(
        intent_id="real-send", notes="lifecycle=EXIT", reason="EXIT", copy_side="SELL", copy_size=1.0,
        wallet_position_before=1.0, copy_notional=100.0, sleeve_id="wallet|BTC", position_id="position-1",
        reduce_only_intended=False,
        fill=SimpleNamespace(coin="BTC", price=100.0, leader_wallet="wallet", leader_fill_id="fill-1"),
    )
    return gateway, intent


def test_set001_ack_is_not_settlement_for_resting_order():
    """SET-001: a successful API ACK for a still-resting order keeps its reservation."""
    ledger = c.ManualLedger(path=TMP / "set001.json")
    _send_with_status(ledger, "ORDER_RESTING", {"exchange_called": True, "oid": "42"})

    assert ledger.reserve_close("wallet|BTC", "next-close", 1.0, 1.0) == 0.0


def test_set003_terminal_reject_status_alone_does_not_clear_reservation():
    """SET-003: clear after reject needs exchange-derived terminal and all-scope no-fill evidence."""
    ledger = c.ManualLedger(path=TMP / "set003.json")
    _send_with_status(ledger, "ORDER_REJECTED", {
        "exchange_called": True,
        "exchange_response": {"status": "ok"},
        "oid": "42",
    })

    assert ledger.reserve_close("wallet|BTC", "next-close", 1.0, 1.0) == 0.0

def test_set003_real_reject_producer_releases_after_reload(monkeypatch):
    """SET-003: the real sender derives definitive reject evidence and releases its reservation."""
    path = TMP / "set003-real.json"
    ledger = c.ManualLedger(path=path)
    assert ledger.reserve_close("wallet|BTC", "real-send", 1.0, 1.0) == 1.0
    gateway, intent = _real_sender(monkeypatch, ledger, {
        "status": "ok", "response": {"data": {"statuses": [{"error": "order rejected"}]}}
    })

    ok, status, result = gateway._send_real(intent, {})
    assert not ok and status == "ORDER_REJECTED"
    assert result["settlement_evidence"] == {
        "terminal_reject": True, "no_fill_proved": True, "oid_accepted": False
    }
    restarted = c.ManualLedger(path=path)
    assert restarted.reserve_close("wallet|BTC", "valid-next-close", 1.0, 1.0) == 1.0


def test_set001_real_resting_oid_stays_reserved_after_reload(monkeypatch):
    """SET-001: the real sender records accepted resting OIDs and retains their cap across restart."""
    path = TMP / "set001-real-resting.json"
    ledger = c.ManualLedger(path=path)
    assert ledger.reserve_close("wallet|BTC", "real-send", 1.0, 1.0) == 1.0
    gateway, intent = _real_sender(monkeypatch, ledger, {
        "status": "ok", "response": {"data": {"statuses": [{"resting": {"oid": 4242}}]}}
    })

    ok, status, result = gateway._send_real(intent, {})
    assert ok and status == "ORDER_RESTING"
    assert result["settlement_evidence"]["oid_accepted"] is True
    restarted = c.ManualLedger(path=path)
    assert restarted.reserve_close("wallet|BTC", "later-close", 1.0, 1.0) == 0.0


def test_set001_real_unreadable_send_stays_held_after_expiry_and_reload(monkeypatch):
    """SET-001: an unparseable exchange status cannot age out a possibly live close."""
    path = TMP / "set001-unreadable.json"
    ledger = c.ManualLedger(path=path)
    assert ledger.reserve_close("wallet|BTC", "real-send", 1.0, 1.0) == 1.0
    gateway, intent = _real_sender(monkeypatch, ledger, {"status": "ok", "response": {"data": {"statuses": []}}})

    ok, status, _result = gateway._send_real(intent, {})
    assert not ok and status == "ORDER_UNKNOWN"
    rows = ledger._close_reserved()
    rows["real-send"]["ts_ms"] = 1
    c.atomic_write_json(ledger._reserve_path, rows)
    restarted = c.ManualLedger(path=path)
    assert restarted.reserve_close("wallet|BTC", "later-close", 1.0, 1.0) == 0.0


def test_set001_partial_ioc_with_resting_recovery_stays_held_after_reload(monkeypatch):
    """SET-001: a partial IOC plus live recovery order retains the unbooked close cap."""
    path = TMP / "set001-partial-recovery.json"
    ledger = c.ManualLedger(path=path)
    assert ledger.reserve_close("wallet|BTC", "real-send", 1.0, 1.0) == 1.0
    gateway, intent = _real_sender(monkeypatch, ledger, {
        "status": "ok", "response": {"data": {"statuses": [{
            "filled": {"oid": 4242, "totalSz": "0.4"}
        }]}}
    })
    gateway._queue_exit_recovery_if_needed = lambda *_a, **_k: True

    ok, status, result = gateway._send_real(intent, {})
    assert ok and status == "ORDER_FILLED" and result["recovery_live"] is True
    restarted = c.ManualLedger(path=path)
    assert restarted.reserve_close("wallet|BTC", "later-close", 1.0, 1.0) == 0.0


def test_set003_unknownoid_open_order_absence_is_not_no_fill_proof(monkeypatch):
    """SET-003: all scopes must be readable, but open-order absence cannot prove no fill."""
    seen = []

    def post_many(_fetcher, payloads, *_args):
        seen.extend(payloads)
        if payloads[0]["type"] == "orderStatus":
            return [{"ok": True, "data": {"status": "unknownOid"}}]
        return [{"ok": True, "data": []} for _ in payloads]

    monkeypatch.setattr(c, "_follower_dex_names", lambda: {"dex-a", "dex-b"})
    monkeypatch.setattr(c._XNET, "post_many", post_many)
    gateway = object.__new__(c.SenderGateway)

    proof = gateway._close_reservation_order_status("55")
    assert proof["state"] == "absent" and "no_fill_proved" not in proof
    assert [query.get("dex", "") for query in seen if query["type"] == "openOrders"] == ["", "dex-a", "dex-b"]


def test_set003_cancelled_partial_status_preserves_only_filled_amount(monkeypatch):
    """SET-003: terminal cancellation releases the unfilled remainder while retaining booked-fill capacity."""
    monkeypatch.setattr(c._XNET, "post_many", lambda *_a, **_k: [{
        "ok": True,
        "data": {"order": {"order": {"status": "canceled", "origSz": "1", "sz": "0.6"}}},
    }])
    gateway = object.__new__(c.SenderGateway)

    status = gateway._close_reservation_order_status("55")
    assert status == {"state": "absent", "filled_size": 0.4, "no_fill_proved": True}


def test_set001_held_reservation_survives_restart_and_expiry_without_starving_other_leader():
    """SET-001: unresolved live orders stay capped after restart; caps remain per leader."""
    path = TMP / "held-restart.json"
    ledger = c.ManualLedger(path=path)
    assert ledger.reserve_close("wallet|BTC", "possibly-live", 1.0, 1.0) == 1.0
    ledger.settle_close("possibly-live", hold=True)
    reservations = ledger._close_reserved()
    reservations["possibly-live"]["ts_ms"] = 1
    c.atomic_write_json(ledger._reserve_path, reservations)

    restarted = c.ManualLedger(path=path)
    assert restarted.reserve_close("wallet|BTC", "later-close", 1.0, 1.0) == 0.0
    assert restarted.reserve_close("wallet2|BTC", "other-leader-close", 1.0, 1.0) == 1.0


def test_fixture_preserves_lane_config_path():
    expected = os.environ.get("SETTLE_TEST_CONFIG_FILE")
    if expected:
        assert os.environ["HL_LIVE_CONFIG_FILE"] == expected
