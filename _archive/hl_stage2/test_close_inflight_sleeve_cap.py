"""Pending close guards serialize one sleeve until exchange truth resolves the order."""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as core


SLEEVE = 0.00154


class LedgerStub:
    def coin_net(self, coin):
        return 0.01

    signed_delta = core.ManualLedger.signed_delta


def make_intent(index):
    fill = core.LeaderFill(
        f"fill-{index}", "0x8067", "BTC", "SELL", 90000.0, SLEEVE, index, "TEST"
    )
    return core.Intent(
        intent_id=f"close-{index}", fill=fill, copy_side="SELL", copy_size=SLEEVE,
        copy_notional=SLEEVE * 90000.0, wallet_mode="LIVE", copy_mode="fixed",
        decision="EXIT_ALLOWED", reason="EXIT", sleeve_id="0x8067|BTC",
        position_id=f"position-{index}", position_direction_before="LONG",
        wallet_position_before=SLEEVE, coin_net_before=0.01,
        reduce_only_intended=True, reduce_only_sent_planned=True, notes="lifecycle=EXIT",
    )


def test_unresolved_close_blocks_new_intent_for_same_sleeve():
    gateway = make_gateway()
    prior = make_intent(1)
    gateway._pending_exit_guard[(prior.sleeve_id, prior.intent_id)] = {
        "intent_id": prior.intent_id, "in_flight": False, "last_status": "ORDER_UNKNOWN",
        "process_id": "test", "ts_ms": core.utc_now_ms(), "position_abs_before": SLEEVE,
    }

    blocked, _ = core.SenderGateway._pending_exit_blocked(gateway, make_intent(2))

    assert blocked


def test_standing_close_blocks_new_intent_even_if_open_status_is_unconfirmed():
    gateway = make_gateway()
    prior = make_intent(3)
    gateway._pending_exit_guard[(prior.sleeve_id, prior.intent_id)] = {
        "intent_id": prior.intent_id, "in_flight": False, "last_status": "ORDER_RESTING",
        "process_id": "test", "ts_ms": core.utc_now_ms(), "position_abs_before": SLEEVE,
    }
    gateway._standing_closes[prior.sleeve_id] = {
        "side": "SELL", "size": SLEEVE, "intent_id": prior.intent_id, "oid": "123",
        "exchange_open_confirmed": False,
    }

    blocked, _ = core.SenderGateway._pending_exit_blocked(gateway, make_intent(4))

    assert blocked


def make_gateway():
    gateway = SimpleNamespace(
        ledger=LedgerStub(), owed=core.OwedCloseQueue(),
        _fresh_exchange_net=lambda coin: 0.01,
        _sleeve_now=lambda intent: SLEEVE,
        _reduce_only_for_intent=core.SenderGateway._reduce_only_for_intent,
        _floor_wire_size=core.SenderGateway._floor_wire_size,
        _resting_lock=core.threading.RLock(), _standing_closes={},
        _pending_exit_guard={}, _pending_exit_lock=core.threading.Lock(), _pending_exit_process_id="test",
    )
    gateway._pending_exit_order_terminal = core.SenderGateway._pending_exit_order_terminal.__get__(gateway, type(gateway))
    return gateway


def test_close_ownership_gate_refuses_unowned_and_allows_owned_close():
    gateway = core.SenderGateway.__new__(core.SenderGateway)
    gateway._audit_proof_block_reason = lambda: ""
    gateway._persisted_exchange_positions = lambda: ({"BTC": 0.0}, "")
    gateway.ledger = SimpleNamespace(coin_net=lambda coin: 0.0)
    gateway._manual_sleeves_for_coin = lambda coin: []
    gateway._ownership_gate_block = lambda intent, status, *args: {"status": status}
    gateway._hold_close_no_ownership = lambda *args: None
    load_json = core.load_json
    core.load_json = lambda *args, **kwargs: {}
    try:
        unowned, _ = core.SenderGateway._pre_send_ownership_gate(gateway, make_intent(1))

        gateway._persisted_exchange_positions = lambda: ({"BTC": SLEEVE}, "")
        gateway.ledger = SimpleNamespace(coin_net=lambda coin: SLEEVE)
        gateway._manual_sleeves_for_coin = lambda coin: [("0x8067", {"signed_size": SLEEVE})]
        owned, detail = core.SenderGateway._pre_send_ownership_gate(gateway, make_intent(2))
    finally:
        core.load_json = load_json

    assert unowned is False
    assert owned is True
    assert detail == {}


def test_terminal_close_guard_does_not_block_another_intent():
    gateway = make_gateway()
    prior = make_intent(5)
    gateway._pending_exit_guard[(prior.sleeve_id, prior.intent_id)] = {
        "intent_id": prior.intent_id, "in_flight": False, "last_status": "ORDER_REJECTED",
        "process_id": "test", "ts_ms": core.utc_now_ms(), "position_abs_before": SLEEVE,
    }

    blocked, _ = core.SenderGateway._pending_exit_blocked(gateway, make_intent(6))

    assert not blocked


def test_order_status_releases_unknown_close_only_when_terminal():
    gateway = make_gateway()
    prior = make_intent(7)
    gateway._pending_exit_guard[(prior.sleeve_id, prior.intent_id)] = {
        "intent_id": prior.intent_id, "in_flight": False, "last_status": "ORDER_UNKNOWN",
        "oid": "123", "process_id": "test", "ts_ms": core.utc_now_ms(),
        "position_abs_before": SLEEVE,
    }
    exchange = core._XNET
    core._XNET = SimpleNamespace(post_many=lambda *args, **kwargs: [{
        "ok": True, "data": {"order": {"status": "canceled", "order": {"status": "canceled"}}},
    }])
    try:
        blocked, _ = core.SenderGateway._pending_exit_blocked(gateway, make_intent(8))
    finally:
        core._XNET = exchange

    assert not blocked


def test_order_status_keeps_unknown_close_while_order_is_open():
    gateway = make_gateway()
    prior = make_intent(9)
    gateway._pending_exit_guard[(prior.sleeve_id, prior.intent_id)] = {
        "intent_id": prior.intent_id, "in_flight": False, "last_status": "EXCHANGE_ERROR",
        "oid": "124", "process_id": "test", "ts_ms": core.utc_now_ms(),
        "position_abs_before": SLEEVE,
    }
    exchange = core._XNET
    core._XNET = SimpleNamespace(post_many=lambda *args, **kwargs: [{
        "ok": True, "data": {"order": {"status": "open", "order": {"status": "open"}}},
    }])
    try:
        blocked, _ = core.SenderGateway._pending_exit_blocked(gateway, make_intent(10))
    finally:
        core._XNET = exchange

    assert blocked


def test_filled_order_stays_guarded_until_ledger_reconciliation():
    gateway = make_gateway()
    prior = make_intent(11)
    gateway._pending_exit_guard[(prior.sleeve_id, prior.intent_id)] = {
        "intent_id": prior.intent_id, "in_flight": False, "last_status": "ORDER_UNKNOWN",
        "oid": "125", "process_id": "test", "ts_ms": core.utc_now_ms(),
        "position_abs_before": SLEEVE,
    }
    exchange = core._XNET
    core._XNET = SimpleNamespace(post_many=lambda *args, **kwargs: [{
        "ok": True, "data": {"order": {"status": "filled", "order": {"status": "filled"}}},
    }])
    try:
        blocked, _ = core.SenderGateway._pending_exit_blocked(gateway, make_intent(12))
    finally:
        core._XNET = exchange

    assert blocked
