"""Per-leader sleeve ownership checks for real copy-fill booking."""
import tempfile
import unittest
from pathlib import Path

import HL_Live_Copy_Service_Core as core


LEADER = "0x" + "a" * 40


def make_intent(side, size, leader=LEADER):
    fill = core.LeaderFill("leader-fill", leader, "BTC", side, 100.0, size, 1, "TEST")
    return core.Intent(
        intent_id="intent", fill=fill, copy_side=side, copy_size=size,
        copy_notional=size * 100.0, wallet_mode="LIVE", copy_mode="fixed",
        decision="EXIT_ALLOWED" if side == "SELL" else "ENTRY_ALLOWED",
        reason="test", sleeve_id=core.ManualLedger.sleeve_id(leader, "BTC"),
        position_id="position", position_direction_before="LONG" if side == "SELL" else "SHORT",
        wallet_position_before=1.0 if side == "SELL" else -1.0, coin_net_before=1.0,
        reduce_only_intended=side == "SELL", reduce_only_sent_planned=side == "SELL",
        notes="lifecycle=EXIT" if side == "SELL" else "lifecycle=ADD",
    )


class LeaderOwnershipInvariantTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.ledger = core.ManualLedger(Path(self.temp.name) / "ledger.json")

    def tearDown(self):
        self.temp.cleanup()

    def seed(self, signed_size, leader=LEADER):
        sleeve = self.ledger.sleeve(leader, "BTC")
        sleeve["signed_size"] = signed_size
        self.ledger._recompute_net()

    def test_leader_long_sell_overshoot_ends_short_owned_by_leader(self):
        """Zero-crossing = reduce + new open (ENG-015, core mechanic; ruling 12-08): the overshoot is booked as a short
        for this leader, not flattened and not left in the account."""
        self.seed(1.0)
        result = self.ledger.apply_copy_fill(
            make_intent("SELL", 2.0), {"side": "SELL", "size": 2.0, "price": 100.0, "copy_fill_id": "long-overclose"}
        )
        sleeve = self.ledger.sleeve(LEADER, "BTC")
        self.assertEqual(self.ledger.wallet_coin_position(LEADER, "BTC"), -1.0)
        self.assertEqual(sleeve["direction"], "SHORT")
        self.assertEqual(sleeve["opened_by_intent_id"], "intent")
        self.assertEqual(result["wallet_position_after"], -1.0)
        self.assertNotIn("ownership_breaches", self.ledger.data)

    def test_leader_short_buy_overshoot_ends_long_owned_by_leader(self):
        leader = "0x" + "b" * 40
        self.seed(-1.0, leader)
        self.ledger.apply_copy_fill(
            make_intent("BUY", 2.0, leader), {"side": "BUY", "size": 2.0, "price": 100.0, "copy_fill_id": "short-overclose"}
        )
        self.assertEqual(self.ledger.wallet_coin_position(leader, "BTC"), 1.0)
        self.assertEqual(self.ledger.sleeve(leader, "BTC")["direction"], "LONG")

    def test_impossible_short_sleeve_with_leader_long_close_is_a_breach(self):
        """Genuinely impossible state: our sleeve is SHORT while the fill says the leader was LONG and closing. The gate
        must record a breach instead of silently booking it. (Expected RED until the engine books the breach.)"""
        self.seed(-1.0)
        result = self.ledger.apply_copy_fill(
            make_intent("SELL", 1.0), {"side": "SELL", "size": 1.0, "price": 100.0, "copy_fill_id": "impossible"})
        self.assertTrue(result.get("ownership_breach"), str(result))
        self.assertTrue(self.ledger.data.get("ownership_breaches"))

    def test_leader_close_fill_is_booked_up_to_zero_without_being_blocked(self):
        self.seed(1.0)
        result = self.ledger.apply_copy_fill(
            make_intent("SELL", 1.0), {"side": "SELL", "size": 1.0, "price": 100.0, "copy_fill_id": "close-to-flat"}
        )
        self.assertEqual(result["ledger_action"], "CLOSED")
        self.assertEqual(self.ledger.wallet_coin_position(LEADER, "BTC"), 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
