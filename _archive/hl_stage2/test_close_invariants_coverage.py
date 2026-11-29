import os
from types import SimpleNamespace

import HL_Live_Copy_Service_Core as c


def _plan(exchange_reads, *, leader_sleeve=10.0, exchange_net=4.0, size=10.0):
    class Ledger:
        def coin_net(self, _key):
            return leader_sleeve

    me = SimpleNamespace(
        ledger=Ledger(),
        _reduce_only_for_intent=lambda _intent: True,
        _floor_wire_size=lambda value, decimals: value,
    )
    me._fresh_exchange_net = lambda _coin: next(exchange_reads)
    intent = SimpleNamespace(
        fill=SimpleNamespace(leader_wallet="0xabc", coin="BTC"),
        copy_side="SELL",
        copy_size=size,
    )
    previous = os.environ.get("HL_LIVE_CLOSE_TO_TARGET")
    os.environ["HL_LIVE_CLOSE_TO_TARGET"] = "true"
    try:
        return c.SenderGateway._close_wire_plan(
            me, intent, size, 2, lambda _wire_size: True, {}, False
        )
    finally:
        if previous is None:
            os.environ.pop("HL_LIVE_CLOSE_TO_TARGET", None)
        else:
            os.environ["HL_LIVE_CLOSE_TO_TARGET"] = previous


def test_close_uses_fill_proven_owned_size_not_exchange_net_clamp():
    result = _plan(iter((4.0,)), leader_sleeve=10.0, exchange_net=4.0, size=10.0)
    assert result[1] == 10.0


def test_unreadable_net_is_reread_once_before_owned_close_is_sent():
    reads = iter((None, 4.0))
    result = _plan(reads, leader_sleeve=10.0, size=10.0)
    assert result[1] == 10.0
    assert next(reads, "exhausted") == "exhausted"
