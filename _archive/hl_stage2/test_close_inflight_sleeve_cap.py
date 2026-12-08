"""Four distinct close intents must share one sleeve's remaining close capacity."""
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


def test_four_distinct_closes_cannot_sell_the_same_full_sleeve():
    gateway = make_gateway()

    planned = [
        core.SenderGateway._close_wire_plan(gateway, make_intent(i), SLEEVE, 5)[1]
        for i in range(4)
    ]

    assert sum(planned) <= SLEEVE + 1e-12, f"four closes planned {sum(planned)} BTC from a {SLEEVE} BTC sleeve"


def test_resting_close_uses_the_same_sleeve_capacity():
    gateway = make_gateway()
    gateway._standing_closes["0x8067|BTC"] = {"side": "SELL", "size": SLEEVE}

    _, planned, _ = core.SenderGateway._close_wire_plan(gateway, make_intent(10), SLEEVE, 5)

    assert planned == 0.0


def make_gateway():
    gateway = SimpleNamespace(
        ledger=LedgerStub(), owed=core.OwedCloseQueue(),
        _fresh_exchange_net=lambda coin: 0.01,
        _sleeve_now=lambda intent: SLEEVE,
        _reduce_only_for_intent=core.SenderGateway._reduce_only_for_intent,
        _floor_wire_size=core.SenderGateway._floor_wire_size,
        _close_cap_state={}, _close_cap_lock=core.threading.Lock(),
        _resting_lock=core.threading.RLock(), _standing_closes={},
    )
    gateway._held_resend = core.SenderGateway._held_resend.__get__(gateway, type(gateway))
    gateway._reserve_close_wire_size = core.SenderGateway._reserve_close_wire_size.__get__(gateway, type(gateway))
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


def test_terminal_partial_fill_releases_only_unfilled_close_reservation():
    gateway = make_gateway()
    intent = make_intent(11)
    timing = {}
    assert core.SenderGateway._reserve_close_wire_size(gateway, intent, SLEEVE, 5, timing) == SLEEVE

    filled = SLEEVE / 2
    core.SenderGateway._release_close_wire_reservation(gateway, intent, timing, filled)

    key = f"{core.normalise_wallet(intent.fill.leader_wallet)}|BTC"
    assert abs(gateway._close_cap_state[key]["reserved"] - filled) < 1e-12
    assert abs(timing["close_cap_reserved"] - filled) < 1e-12
