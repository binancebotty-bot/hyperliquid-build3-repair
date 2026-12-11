#!/usr/bin/env python3
"""Through-the-guard test (coordinator 20261211 13:35Z): does the owed-close clear in _owed_stuck_check (core ~8685-8710)
ever drop an owed close while the exchange still holds the position it was for?
Scenario (loss case): leader L1 has an owed close on BTC (held). L1's sleeve is flat and the leader fills prove zero owned,
so the guard runs. The exchange's +1 BTC is L1's own (its sleeve was lost upstream). Leader L2's sleeve is +1, which matches
the exchange coin net numerically. The coin-net check passes, so the guard clears L1's owed close while L1's position is open.
Expected: FAIL if the guard lets the loss through (the owed entry is cleared). PASS if the guard keeps it.
The guard checks only coin-level nets, not which leader owns the exchange position, so this case is reachable only after a
ledger sleeve is lost upstream.
Run: HL_LIVE_ENV_FILE=/nonexistent python -u test_core_owed_close_guard_20261211.py"""
import os, sys, tempfile, unittest
import unittest.mock
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("HL_LIVE_ENV_FILE", "/nonexistent")
os.environ.setdefault("HL_LEADER_NETWORK", "testnet")
os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
import HL_Live_Copy_Service_Core as core  # noqa: E402

L1 = "0x" + "1" * 40
L2 = "0x" + "2" * 40


class FakeLedger:
    def __init__(self):
        self._sleeves = {(L1.lower(), "BTC"): 0.0, (L2.lower(), "BTC"): 1.0}

    def wallet_coin_position(self, wallet, coin):
        return self._sleeves.get((str(wallet).lower(), str(coin).upper()), 0.0)

    def coin_net(self, coin):
        return sum(v for (w, c), v in self._sleeves.items() if c == str(coin).upper())


class OwedCloseSurvivesFlatSleeve(unittest.TestCase):
    def test_owed_close_for_L1_is_not_cleared_while_exchange_holds_btc(self):
        gw = object.__new__(core.SenderGateway)
        gw.ledger = FakeLedger()
        gw.owed = core.OwedCloseQueue(Path(tempfile.mkdtemp()) / "owed.json")
        gw.owed.add(L1, "BTC", "SELL", 0.5, "intent-1", 1)
        gw.owed._data[gw.owed._key(L1, "BTC")]["held"] = True
        gw.audit = unittest.mock.Mock()
        with unittest.mock.patch.object(core.SenderGateway, "_fill_proven_owned_strict", return_value=0.0), \
                unittest.mock.patch.object(gw, "_fresh_exchange_net", return_value=1.0, create=True):
            gw._owed_stuck_check()
        self.assertIsNotNone(gw.owed.get(L1, "BTC"),
                             msg="owed close for L1 cleared while the exchange still holds 1 BTC (coin nets match via L2)")


class OwedCloseClearsWhenCoinFlat(unittest.TestCase):
    """Positive control: with the coin flat on the exchange and the sleeve proven flat, the owed close is cleared (moot)."""

    def test_owed_close_cleared_when_coin_flat_on_exchange(self):
        gw = object.__new__(core.SenderGateway)
        gw.ledger = FakeLedger()
        gw.ledger._sleeves = {(L1.lower(), "BTC"): 0.0, (L2.lower(), "BTC"): 0.0}
        gw.owed = core.OwedCloseQueue(Path(tempfile.mkdtemp()) / "owed.json")
        gw.owed.add(L1, "BTC", "SELL", 0.5, "intent-1", 1)
        gw.owed._data[gw.owed._key(L1, "BTC")]["held"] = True
        gw.audit = unittest.mock.Mock()
        with unittest.mock.patch.object(core.SenderGateway, "_fill_proven_owned_strict", return_value=0.0), \
                unittest.mock.patch.object(gw, "_fresh_exchange_net", return_value=0.0, create=True):
            gw._owed_stuck_check()
        self.assertIsNone(gw.owed.get(L1, "BTC"), msg="flat coin and flat sleeve should clear the moot owed close")


if __name__ == "__main__":
    unittest.main(verbosity=2)
