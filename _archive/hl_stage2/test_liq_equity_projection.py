#!/usr/bin/env python3
"""The follower liquidation projection reads the account equity the way a unified-margin account holds it: collateral
sits in spot USDC, and the perp accountValue is 0. Equity 0 or an unreadable spot read is never used silently; the
projection returns None with a reason, so the parity check fails closed as unverified.

Run: python -m pytest -q test_liq_equity_projection.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = tempfile.mkdtemp(prefix="liq_equity_projection_")
os.environ.update({"HL_LIVE_AUDIT_DIR": TMP, "HL_LIVE_ENV_FILE": os.path.join(TMP, "missing.env"), "HL_LIVE_WS_ENABLED": "0"})
import HL_Live_Copy_Service_Core as c  # noqa: E402

WALLET = "0x" + "b" * 40


def make_intent(side="BUY", size=3.8):
    fill = c.LeaderFill("fill-eq", WALLET, "NEAR", side, 3.1, 10.0, c.utc_now_ms(), "TEST")
    return c.Intent("intent-eq", fill, side, size, 12.0, "ON", "proportional", "ENTRY_ALLOWED", "",
                    f"sleeve:{WALLET}:NEAR", "position-eq", "LONG", 0.0, 0.0, False, False,
                    c.utc_now_ms(), "lifecycle=ENTRY")


def raw_unified(account_value):
    # unified account: perp summary carries accountValue (0 here), collateral is in spot (not in this raw)
    return {"crossMarginSummary": {"accountValue": str(account_value)}, "crossMaintenanceMarginUsed": "0.5",
            "assetPositions": []}


class FollowerEquityProjectionTest(unittest.TestCase):
    def projection(self, snap, intent=None):
        snap.setdefault("account_mode", "unified")  # these cases are the unified account; mode is covered in test_liq_account_mode.py
        snap_file = Path(TMP) / f"snap_{c.utc_now_ms()}.json"
        snap_file.write_text(json.dumps(snap), encoding="utf-8")
        c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE = snap_file
        sender = object.__new__(c.SenderGateway)
        sender._is_isolated_only = lambda coin: False
        sender._meta_cache = {"NEAR": {"maxLeverage": 20}}
        return sender._follower_projected_liq_px(intent or make_intent(), 3.1)

    def test_spot_usdc_counts_as_equity_when_perp_value_is_zero(self):
        snap = {"raw": raw_unified(0), "spot_usdc_total": 707.78658, "spot_usdc_read_ok": True}
        liq, why = self.projection(snap)
        self.assertIsNotNone(liq, why)
        # with $707.79 of equity a 3.8-unit long is nowhere near liquidation: the projection is far from the mark
        self.assertLess(liq, 3.1 * 0.5, why)

    def test_zero_equity_fails_closed_with_reason(self):
        snap = {"raw": raw_unified(0), "spot_usdc_total": 0.0, "spot_usdc_read_ok": True}
        liq, why = self.projection(snap)
        self.assertIsNone(liq)
        self.assertIn("equity", why)

    def test_unreadable_spot_fails_closed_with_reason(self):
        snap = {"raw": raw_unified(0), "spot_usdc_total": None, "spot_usdc_read_ok": False}
        liq, why = self.projection(snap)
        self.assertIsNone(liq)
        self.assertIn("unreadable", why)

    def test_missing_spot_fields_fail_closed(self):
        liq, why = self.projection({"raw": raw_unified(0)})
        self.assertIsNone(liq)
        self.assertIn("equity", why)

    def test_perp_value_still_used_when_positive(self):
        snap = {"raw": raw_unified(500.0), "spot_usdc_total": 0.0, "spot_usdc_read_ok": True}
        liq, why = self.projection(snap)
        self.assertIsNotNone(liq, why)


if __name__ == "__main__":
    unittest.main()
