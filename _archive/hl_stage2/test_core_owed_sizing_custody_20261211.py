"""Held close custody: sizing must not tombstone debt merely because its sleeve is flat."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import HL_Live_Copy_Service_Core as c

A, D = "0x" + "a" * 40, "0x" + "d" * 40
PRIOR = "lane9-prior-held-owed"
COIN = "BTC"


class HeldOwedSizingCustody(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "owed.json"
        proof = Path(tmp.name) / "copy_fills.csv"
        self.addCleanup(patch.stopall)
        patch.object(c, "LIVE_FILLS_CSV", proof).start()
        patch.dict(os.environ, {"HL_LIVE_CLOSE_TO_TARGET": "1"}).start()
        proof.write_text("leader_wallet,coin,side,fill_size,source\n", encoding="utf-8")
        self.gw = object.__new__(c.SenderGateway)
        self.gw.ledger = c.ManualLedger(path=Path(tmp.name) / "ledger.json")
        self.gw.ledger.sleeve(A, COIN)["signed_size"] = 0.0
        self.gw.owed = c.OwedCloseQueue(self.path)
        self.gw.audit = Mock()
        self.intent = NS(fill=NS(leader_wallet=A, coin=COIN), copy_side="SELL", reason="REDUCE",
                         reduce_only_intended=True, intent_id="next-close")
        self.assertEqual(self.gw._fill_proven_owned_strict(self.intent), 0.0)
        self.assertTrue(self.gw.owed.add(A, COIN, "SELL", 0.5, PRIOR, c.utc_now_ms(), sleeve_after=0, held=True))
        self.original = self.gw.owed.get(A, COIN)

    def net(self, value):
        self.gw.ledger.sleeve(D, COIN)["signed_size"] = value
        self.gw.ledger._recompute_net(self.gw.ledger.data)
        self.gw._fresh_exchange_net = Mock(return_value=value)
        self.assertEqual(self.gw.ledger.coin_net(COIN), value)
        self.assertEqual(self.gw._sleeve_now(self.intent), 0.0)

    def check_sizing(self, lag):
        self.net(1.0)
        result = self.gw._close_wire_plan(self.intent, 0.5, 2, lambda _: True, {}, lag)
        self.assertEqual(result[1], 0.0, result)
        memory = self.gw.owed.get(A, COIN)
        fresh = c.OwedCloseQueue(self.path)
        evidence = (memory, fresh.get(A, COIN), PRIOR in fresh._cleared_intent_ids)
        self.assertEqual(evidence, (self.original, self.original, False),
                         f"wire size was zero but owed row/tombstone changed: {evidence!r}")

    def test_normal_close_sizing_keeps_held_owed_at_nonzero_net(self):
        self.check_sizing(False)

    def test_lag_close_sizing_keeps_held_owed_at_nonzero_net(self):
        self.check_sizing(True)

    def test_existing_sweep_keeps_live_net(self):
        self.net(1.0)
        self.gw._owed_stuck_check()
        fresh = c.OwedCloseQueue(self.path)
        self.assertEqual(fresh.get(A, COIN), self.original)
        self.assertNotIn(PRIOR, fresh._cleared_intent_ids)

    def test_existing_sweep_clears_genuinely_flat_net(self):
        self.net(0.0)
        self.gw._owed_stuck_check()
        fresh = c.OwedCloseQueue(self.path)
        self.assertIsNone(fresh.get(A, COIN))
        self.assertIn(PRIOR, fresh._cleared_intent_ids)


if __name__ == "__main__":
    unittest.main()
