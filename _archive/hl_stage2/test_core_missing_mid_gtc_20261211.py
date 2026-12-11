#!/usr/bin/env python3
"""Reviewer B Part M fault (2): with no accurate mid, the 429 entry-add recovery must not guess a GTC resting price.
Boss's tolerance ruling: no accurate price = loud failure, not a guess. Red-first; a FAIL is a finding (no engine edit here).
Run: HL_LIVE_ENV_FILE=/nonexistent python -u test_core_missing_mid_gtc_20261211.py
INVARIANT: reviewer B Part M candidate fault (2) vs Boss tolerance ruling (7292 / 8222-8228), coordinator 20261211 13:15Z"""
import os, sys, threading, unittest
from types import SimpleNamespace
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("HL_LIVE_ENV_FILE", "/nonexistent")
os.environ.setdefault("HL_LEADER_NETWORK", "testnet"); os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
import HL_Live_Copy_Service_Core as core  # noqa: E402

class MissingMidNoGuess(unittest.TestCase):
    def _gateway(self, mids):
        gw = object.__new__(core.SenderGateway)
        gw._exchange_rate_limit_cooldown_until_ms = 0
        gw.audit = mock.Mock()
        gw._pre_exchange_asset_safety = mock.Mock(return_value=(True, {}))
        gw._format_limit_px = mock.Mock(return_value=10.0)
        gw._fetch_all_mids = mock.Mock(return_value=mids)
        gw._fetch_all_mids_snapshot = mock.Mock(return_value=(0, mids))
        gw._already_resting_block = mock.Mock(return_value=None)
        gw._place_order = mock.Mock(return_value={})
        gw._parse_hl_response = mock.Mock(return_value=(True, "ORDER_FILLED", "1", ""))
        return gw

    def _intent(self):
        fill = SimpleNamespace(timestamp_ms=1000, leader_wallet="wallet", leader_fill_id="fill", coin="BTC", price=10.0)
        return SimpleNamespace(notes="lifecycle=ENTRY", reason="ENTRY", wallet_position_before=0, copy_side="BUY",
                               copy_size=1.0, fill=fill, intent_id="intent")

    def test_no_accurate_mid_never_places_a_gtc_guess(self):
        gw = self._gateway({})  # the mid is unavailable
        with mock.patch.dict(os.environ, {"HL_LIVE_ENTRY_ADD_RATE_LIMIT_RECOVERY_MAX_AGE_MS": "0"}):
            with mock.patch.object(core.time, "sleep", return_value=None):
                gw._entry_add_rate_limit_recovery(mock.Mock(), "BTC", self._intent(), 2, 1.0, 10.0, 10.0, "429", {}, {})
        tifs = [c.args[5] if len(c.args) > 5 else c.kwargs.get("tif") for c in gw._place_order.call_args_list]  # _place_order(exchange, sdk_coin, is_buy, size, px, tif, ...)
        self.assertFalse(any(t == "Gtc" for t in tifs),
                         f"no accurate mid but a GTC order was placed at a guessed resting price: tifs={tifs}")

if __name__ == "__main__":
    unittest.main(verbosity=2)
