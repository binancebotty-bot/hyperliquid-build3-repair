#!/usr/bin/env python3
"""Liquidation projection by account mode. A standard account's margin is its perp accountValue only, so idle spot USDC
must not make a risky entry look safe. A unified account's margin includes spot USDC. An unknown mode fails closed.
Mainnet keeps the strict rule: spot counts only on an explicitly unified account, and nothing is assumed.

Run: python -m unittest -q test_liq_account_mode.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = tempfile.mkdtemp(prefix="liq_account_mode_")
os.environ.update({"HL_LIVE_AUDIT_DIR": TMP, "HL_LIVE_ENV_FILE": os.path.join(TMP, "missing.env"), "HL_LIVE_WS_ENABLED": "0"})
import HL_Live_Copy_Service_Core as c  # noqa: E402

WALLET = "0x" + "b" * 40
MARK = 3.1
LEADER_DISTANCE = 0.30  # the safest leader's liquidation sits 30% from the mark


def make_intent(size):
    fill = c.LeaderFill("fill-mode", WALLET, "NEAR", "BUY", MARK, 10.0, c.utc_now_ms(), "TEST")
    return c.Intent("intent-mode", fill, "BUY", size, 12.0, "ON", "proportional", "ENTRY_ALLOWED", "",
                    f"sleeve:{WALLET}:NEAR", "position-mode", "LONG", 0.0, 0.0, False, False,
                    c.utc_now_ms(), "lifecycle=ENTRY")


def raw(perp_value):
    return {"crossMarginSummary": {"accountValue": str(perp_value)}, "crossMaintenanceMarginUsed": "0.5",
            "assetPositions": []}


def distance(liq):
    """Follower distance from the mark, the way liq_parity_block measures it (a long with liq <= 0 is 100% away)."""
    return 1.0 if liq <= 0 else abs(MARK - liq) / MARK


class AccountModeProjectionTest(unittest.TestCase):
    def projection(self, snap, size=60.0):
        snap_file = Path(TMP) / f"snap_{c.utc_now_ms()}_{size}.json"
        snap_file.write_text(json.dumps(snap), encoding="utf-8")
        c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE = snap_file
        sender = object.__new__(c.SenderGateway)
        sender._is_isolated_only = lambda coin: False
        sender._meta_cache = {"NEAR": {"maxLeverage": 20}}
        return sender._follower_projected_liq_px(make_intent(size), MARK)

    def test_standard_account_ignores_idle_spot_and_blocks_risky_entry(self):
        # perp 50, idle spot 707, size 60, leader 30%: the spot is not margin on a standard account, so it must block
        snap = {"raw": raw(50), "account_mode": "standard", "spot_usdc_total": 707.0, "spot_usdc_read_ok": True}
        liq, why = self.projection(snap)
        self.assertIsNotNone(liq, why)
        self.assertLess(distance(liq), LEADER_DISTANCE, f"standard account must block: liq={liq} {why}")

    def test_unified_account_counts_spot_and_passes_same_entry(self):
        snap = {"raw": raw(50), "account_mode": "unified", "spot_usdc_total": 707.0, "spot_usdc_read_ok": True}
        liq, why = self.projection(snap)
        self.assertIsNotNone(liq, why)
        self.assertGreaterEqual(distance(liq), LEADER_DISTANCE, f"unified account must pass: liq={liq} {why}")

    def test_unknown_mode_fails_closed(self):
        snap = {"raw": raw(50), "spot_usdc_total": 707.0, "spot_usdc_read_ok": True}
        liq, why = self.projection(snap)
        self.assertIsNone(liq)
        self.assertIn("mode unknown", why)

    def test_standard_account_with_zero_perp_fails_closed_even_with_idle_spot(self):
        snap = {"raw": raw(0), "account_mode": "standard", "spot_usdc_total": 707.0, "spot_usdc_read_ok": True}
        liq, why = self.projection(snap)
        self.assertIsNone(liq)
        self.assertIn("equity", why)

    def test_mainnet_strict_standard_never_uses_spot(self):
        saved = c.FOLLOWER_NETWORK
        c.FOLLOWER_NETWORK = "mainnet"
        try:
            snap = {"raw": raw(0), "account_mode": "standard", "spot_usdc_total": 707.0, "spot_usdc_read_ok": True}
            liq, why = self.projection(snap)
            self.assertIsNone(liq)
            self.assertIn("equity", why)
        finally:
            c.FOLLOWER_NETWORK = saved

    def test_mainnet_strict_unknown_mode_fails_closed(self):
        saved = c.FOLLOWER_NETWORK
        c.FOLLOWER_NETWORK = "mainnet"
        try:
            snap = {"raw": raw(50), "spot_usdc_total": 707.0, "spot_usdc_read_ok": True}
            liq, why = self.projection(snap)
            self.assertIsNone(liq)
            self.assertIn("mode unknown", why)
        finally:
            c.FOLLOWER_NETWORK = saved

    def test_mainnet_unified_still_counts_spot_only_when_read_succeeded(self):
        saved = c.FOLLOWER_NETWORK
        c.FOLLOWER_NETWORK = "mainnet"
        try:
            snap = {"raw": raw(0), "account_mode": "unified", "spot_usdc_total": None, "spot_usdc_read_ok": False}
            liq, why = self.projection(snap)
            self.assertIsNone(liq)
            self.assertIn("unreadable", why)
        finally:
            c.FOLLOWER_NETWORK = saved

    def test_classify_account_abstraction_answers(self):
        self.assertEqual(c.classify_account_abstraction("unifiedAccount"), "unified")
        self.assertEqual(c.classify_account_abstraction("portfolioMargin"), "unified")
        self.assertEqual(c.classify_account_abstraction("disabled"), "standard")
        self.assertEqual(c.classify_account_abstraction("dexAbstraction"), "unknown")
        self.assertEqual(c.classify_account_abstraction(None), "unknown")
        self.assertEqual(c.classify_account_abstraction({}), "unknown")


if __name__ == "__main__":
    unittest.main()
