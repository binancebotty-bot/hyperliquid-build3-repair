"""Boss ruling 10 Dec (simplified): an unreadable 24h notional never blocks a copy of the leader's own open or add;
it copies with a CRITICAL alert. The universe refresh is hourly, so no synchronous refresh on a miss.
Run alone: python -m unittest -v test_unknown_coin_20261210   (fresh process; offline; testnet only)."""
import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

_TMP = Path(tempfile.mkdtemp(prefix="unknown_coin_"))
os.environ.update(HL_LEADER_NETWORK="testnet", HL_FOLLOWER_NETWORK="testnet",
                  HL_LIVE_AUDIT_DIR=str(_TMP), HL_LIVE_ENV_FILE=str(_TMP / "absent.env"),
                  HL_LIVE_WS_ENABLED="0", HL_LIVE_SCOPE_SWEEP_THREAD="0",
                  HL_LIVE_PREWARM_SYMBOL_META="0", HL_LIVE_PREWARM_SDK_CLIENT="0")


def _snapshot(coins):
    return {"symbols": {c: {"canonical_symbol": c} for c in coins}, "snapshot_id": "snap-test"}


class UnknownCoinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = importlib.import_module("HL_Live_Copy_Service_Core")

    def setUp(self):
        self.snap = _TMP / ("snap-%s.json" % self._testMethodName)
        self.snap.write_text(json.dumps(_snapshot(["BTC", "ETH"])), encoding="utf-8")
        self.p1 = patch.object(self.c, "ASSET_UNIVERSE_SNAPSHOT_FILE", self.snap)
        self.p1.start()
        self.c._COIN_KEY_CACHE = (None, {})

    def tearDown(self):
        self.p1.stop()

    # (3) unreadable 24h notional must not block the leader's own open or add
    def test_unreadable_notional_does_not_block_open_or_add(self):
        cfg = self.c.ConfigManager.__new__(self.c.ConfigManager)
        cfg.config = {"global_controls": {"min_24h_notional_usd": 10000}}
        with patch.object(self.c, "day_notional_usd", return_value=None):
            ok, reason = cfg.liquidity_block("BTC")
        self.assertTrue(ok, reason)
        self.assertIn("24H_NOTIONAL_UNREADABLE", reason)
        self.assertIn("CRITICAL", reason)

    def test_illiquid_market_still_blocks_opens_and_adds(self):
        cfg = self.c.ConfigManager.__new__(self.c.ConfigManager)
        cfg.config = {"global_controls": {"min_24h_notional_usd": 10000}}
        with patch.object(self.c, "day_notional_usd", return_value=500.0):
            ok, reason = cfg.liquidity_block("BTC")
        self.assertFalse(ok)
        self.assertIn("ILLIQUID_BELOW_24H_NOTIONAL", reason)


if __name__ == "__main__":
    unittest.main()
