"""Red tests for the follower close sleeve cap. Run: python test_close_sleeve_cap_red.py"""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as core


class LedgerStub:
    def __init__(self, exchange_net):
        self.exchange_net = exchange_net

    def coin_net(self, coin):
        return self.exchange_net

    signed_delta = core.ManualLedger.signed_delta


def make_world(sleeve=1.0, exchange_net=5.0):
    g = SimpleNamespace(
        ledger=LedgerStub(exchange_net),
        owed=core.OwedCloseQueue(),
        _fresh_exchange_net=lambda coin: exchange_net,
        _sleeve_now=lambda intent: sleeve,
        _reduce_only_for_intent=core.SenderGateway._reduce_only_for_intent,
        _floor_wire_size=core.SenderGateway._floor_wire_size,
    )
    g._held_resend = core.SenderGateway._held_resend.__get__(g, core.SenderGateway)
    return g


def make_exit_intent(size):
    fill = core.LeaderFill(
        "fill-close-sleeve-cap", "leader", "PNUT", "SELL", 1.0, size, 1, "TEST"
    )
    return core.Intent(
        intent_id="intent-close-sleeve-cap",
        fill=fill,
        copy_side="SELL",
        copy_size=size,
        copy_notional=size,
        wallet_mode="LIVE",
        copy_mode="fixed",
        decision="EXIT_ALLOWED",
        reason="EXIT",
        sleeve_id="leader|PNUT",
        position_id="position-close-sleeve-cap",
        position_direction_before="LONG",
        wallet_position_before=1.0,
        coin_net_before=5.0,
        reduce_only_intended=True,
        reduce_only_sent_planned=True,
        notes="lifecycle=EXIT",
    )


def plan(size, ledger_may_lag=False):
    g = make_world()
    intent = make_exit_intent(size)
    return core.SenderGateway._close_wire_plan(
        g, intent, size, 4, None, ledger_may_lag=ledger_may_lag
    )


class CloseSleeveCapRedTests(unittest.TestCase):
    def test_control_close_within_sleeve_keeps_requested_size(self):
        self.assertEqual(plan(0.5, ledger_may_lag=False)[1], 0.5)

    def test_close_size_is_capped_to_sleeve_when_ledger_is_current(self):
        self.assertLessEqual(plan(2.0, ledger_may_lag=False)[1], 1.0)

    def test_close_size_is_capped_to_sleeve_when_ledger_may_lag(self):
        self.assertLessEqual(plan(2.0, ledger_may_lag=True)[1], 1.0)

    def test_replayed_close_size_is_capped_to_current_sleeve(self):
        sent_row = {
            "intent_id": "intent-replayed-close",
            "leader_wallet": "leader",
            "coin": "PNUT",
            "side": "SELL",
            "leader_fill_id": "fill-replayed-close",
            "copy_size": "2.0",
            "copy_notional": "2.0",
            "limit_price": "1.0",
            "leader_fill_timestamp_ms": "1",
            "wallet_position_before": "1.0",
            "coin_net_before": "5.0",
            "reduce_only_sent": "true",
        }
        matcher = SimpleNamespace()
        replayed = core.CopyFillMatcher._intent_from_send_attempt(matcher, sent_row)
        g = make_world()
        _, wire_size, _ = core.SenderGateway._close_wire_plan(
            g, replayed, replayed.copy_size, 4, None, ledger_may_lag=False
        )
        self.assertLessEqual(wire_size, 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
