#!/usr/bin/env python3
"""Close side of the known-external ruling (Boss 10 Dec 2026, coordinator note 09:12Z): the engine holds a sleeve in a coin
and the follower also holds an outside position in it (known_external_coins). A leader close must go through, sized from
the engine's own sleeve only. The outside size is never touched, adopted or closed, and it must not block the close.
A coin with no listing keeps the unexplained-position block.

Run: python -m pytest -q test_known_external_close_20261210.py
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
TMP = tempfile.mkdtemp(prefix="known_external_close_")
os.environ.update({"HL_LIVE_AUDIT_DIR": TMP, "HL_LIVE_ENV_FILE": os.path.join(TMP, "missing.env"), "HL_LIVE_WS_ENABLED": "0"})
import _test_isolation  # noqa: E402,F401
import HL_Live_Copy_Service_Core as c  # noqa: E402

WALLET = "0x" + "a" * 40
LIVE_CFG = Path(TMP) / "live_config.json"
_ORIG_LIVE_CONFIG = c.LIVE_CONFIG_FILE


def make_close(coin, copy_size):
    fill = c.LeaderFill("fill-close", WALLET, coin, "SELL", 100.0, copy_size, c.utc_now_ms(), "TEST")
    return c.Intent("intent-close", fill, "SELL", copy_size, 100.0 * copy_size, "ON", "fixed", "ENTRY_ALLOWED", "",
                    f"sleeve:{WALLET}:{coin}", "position-close", "LONG", 0.05, 0.05 - copy_size, True, True,
                    c.utc_now_ms(), "lifecycle=EXIT")


class KnownExternalCloseTest(unittest.TestCase):
    def tearDown(self):
        c.LIVE_CONFIG_FILE = _ORIG_LIVE_CONFIG

    def gate(self, known, exchange_size, sleeve_size=0.05):
        LIVE_CFG.write_text(json.dumps({"known_external_coins": known, "wallets": {}, "global_controls": {}}), encoding="utf-8")
        c.LIVE_CONFIG_FILE = LIVE_CFG
        snap_file = Path(TMP) / f"snap_{c.utc_now_ms()}.json"
        snap_file.write_text(json.dumps({"raw": {"assetPositions": []}, "xyz_read_ok": True,
                                         "positions_by_coin": {"XYZ:PLTR": exchange_size}}), encoding="utf-8")
        c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE = snap_file
        sender = object.__new__(c.SenderGateway)
        sender.cfg = SimpleNamespace(master_switch_now=lambda: True, send_mode_now=lambda: "ON")
        sender.ledger = SimpleNamespace(coin_net=lambda k: sleeve_size)
        sender._audit_proof_block_reason = lambda: ""
        sender._manual_sleeves_for_coin = lambda coin: [(WALLET, {"signed_size": sleeve_size})]
        held = []
        sender._hold_close_no_ownership = lambda intent, reason: held.append(reason)
        ok, res = sender._pre_send_ownership_gate(make_close("XYZ:PLTR", 0.05))
        return ok, res, held

    def test_close_of_sleeve_goes_through_when_coin_is_known_external(self):
        # engine sleeve 0.05 long; the follower also holds 0.078 long outside the engine
        ok, res, held = self.gate(["XYZ:PLTR"], exchange_size=0.128)
        self.assertTrue(ok, f"a sleeve close must not be blocked by an outside holding: {res}")
        self.assertEqual(held, [], "the close must not be held as no-ownership")

    def test_close_still_blocked_when_coin_is_not_known_external(self):
        ok, res, held = self.gate([], exchange_size=0.128)
        self.assertFalse(ok)
        self.assertEqual(res["status"], "OWNERSHIP_GATE_UNEXPLAINED_EXCHANGE_POSITION")


if __name__ == "__main__":
    unittest.main()
