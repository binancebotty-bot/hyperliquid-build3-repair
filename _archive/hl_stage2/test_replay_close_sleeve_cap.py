"""Stored-row replay red for the sleeve cap. Run: python test_replay_close_sleeve_cap.py"""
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


class ReplayCloseSleeveCapTests(unittest.TestCase):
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
