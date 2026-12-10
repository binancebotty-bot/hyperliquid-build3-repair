#!/usr/bin/env python3
"""G1 red test (Boss 10 Dec 09:14Z): the engine knows only its own per-leader sleeves. Coins the follower holds outside the
engine are irrelevant: an entry is never blocked by them, and a close of our own sleeve is never blocked by them.
The unexplained-exchange-position gate and the known_external_coins exemption are removed.

Run: python -m pytest -q test_gate_removal_g1_20261210.py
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
TMP = tempfile.mkdtemp(prefix="gate_removal_g1_")
os.environ.update({"HL_LIVE_AUDIT_DIR": TMP, "HL_LIVE_ENV_FILE": os.path.join(TMP, "missing.env"), "HL_LIVE_WS_ENABLED": "0"})
import _test_isolation  # noqa: E402,F401
import HL_Live_Copy_Service_Core as c  # noqa: E402

WALLET = "0x" + "a" * 40
COIN = "XYZ:PLTR"
_ORIG_LIVE_CONFIG = c.LIVE_CONFIG_FILE


def make_entry():
    fill = c.LeaderFill("fill-g1-entry", WALLET, COIN, "BUY", 100.0, 1.0, c.utc_now_ms(), "TEST")
    return c.Intent("intent-g1-entry", fill, "BUY", 1.0, 100.0, "ON", "fixed", "ENTRY_ALLOWED", "",
                    f"sleeve:{WALLET}:{COIN}", "position-g1", "LONG", 0.0, 0.0, False, False,
                    c.utc_now_ms(), "lifecycle=ENTRY")


def make_close(copy_size):
    fill = c.LeaderFill("fill-g1-close", WALLET, COIN, "SELL", 100.0, copy_size, c.utc_now_ms(), "TEST")
    return c.Intent("intent-g1-close", fill, "SELL", copy_size, 100.0 * copy_size, "ON", "fixed", "ENTRY_ALLOWED", "",
                    f"sleeve:{WALLET}:{COIN}", "position-g1", "LONG", 0.05, 0.05 - copy_size, True, True,
                    c.utc_now_ms(), "lifecycle=EXIT")


class GateRemovalG1Test(unittest.TestCase):
    def setUp(self):
        cfg = Path(TMP) / f"live_config_{c.utc_now_ms()}.json"
        cfg.write_text(json.dumps({"wallets": {}, "global_controls": {}}), encoding="utf-8")
        c.LIVE_CONFIG_FILE = cfg
        snap = Path(TMP) / f"snap_{c.utc_now_ms()}.json"
        # the follower holds 0.078 PLTR outside the engine; the engine's own sleeve is 0.05 long
        snap.write_text(json.dumps({"raw": {"assetPositions": []}, "xyz_read_ok": True,
                                    "positions_by_coin": {COIN: 0.128}}), encoding="utf-8")
        c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE = snap

    def tearDown(self):
        c.LIVE_CONFIG_FILE = _ORIG_LIVE_CONFIG

    def sender(self, sleeve_size):
        s = object.__new__(c.SenderGateway)
        s.cfg = SimpleNamespace(master_switch_now=lambda: True, send_mode_now=lambda: "ON")
        s.ledger = SimpleNamespace(coin_net=lambda k: sleeve_size)
        s._audit_proof_block_reason = lambda: ""
        s._manual_sleeves_for_coin = lambda coin: [(WALLET, {"signed_size": sleeve_size})]
        s.held = []
        s._hold_close_no_ownership = lambda intent, reason: s.held.append(reason)
        return s

    def test_entry_is_not_blocked_by_an_outside_holding(self):
        ok, res = self.sender(0.0)._pre_send_ownership_gate(make_entry())
        self.assertTrue(ok, f"an entry must not be blocked by coins held outside the engine: {res}")

    def test_close_of_own_sleeve_goes_through_despite_an_outside_holding(self):
        s = self.sender(0.05)
        ok, res = s._pre_send_ownership_gate(make_close(0.05))
        self.assertTrue(ok, f"a sleeve close must not be blocked by an outside holding: {res}")
        self.assertEqual(s.held, [], "the close must not be held as no-ownership")


if __name__ == "__main__":
    unittest.main()
