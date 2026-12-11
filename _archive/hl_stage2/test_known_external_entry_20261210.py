#!/usr/bin/env python3
"""Boss ruling (10 Dec 2026, 09:10Z): when the follower holds a coin outside the engine (known_external_coins, e.g. XYZ:PLTR)
and a leader trades it, the engine copies the leader into its OWN per-leader sleeve only. The outside holding is never
touched, adopted or closed, and it must not block the copy.

Run: python -m pytest -q test_known_external_entry_20261210.py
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
TMP = tempfile.mkdtemp(prefix="known_external_entry_")
os.environ.update({"HL_LIVE_AUDIT_DIR": TMP, "HL_LIVE_ENV_FILE": os.path.join(TMP, "missing.env"), "HL_LIVE_WS_ENABLED": "0"})
import _test_isolation  # noqa: E402,F401
import HL_Live_Copy_Service_Core as c  # noqa: E402

WALLET = "0x" + "a" * 40
_ORIG_LIVE_CONFIG = c.LIVE_CONFIG_FILE
LIVE_CFG = Path(TMP) / "live_config.json"


def make_intent(coin, lifecycle, before=0.0):
    side = "BUY"
    fill = c.LeaderFill("fill-ext", WALLET, coin, side, 100.0, 1.0, c.utc_now_ms(), "TEST")
    return c.Intent("intent-ext", fill, side, 1.0, 100.0, "ON", "fixed", "ENTRY_ALLOWED", "",
                    f"sleeve:{WALLET}:{coin}", "position-ext", "LONG", before, before, False, False,
                    c.utc_now_ms(), f"lifecycle={lifecycle}")


class KnownExternalEntryTest(unittest.TestCase):
    def tearDown(self):
        c.LIVE_CONFIG_FILE = _ORIG_LIVE_CONFIG

    def gate(self, coin, lifecycle, known, ledger_net=0.0, before=0.0):
        LIVE_CFG.write_text(json.dumps({"known_external_coins": known, "wallets": {}, "global_controls": {}}), encoding="utf-8")
        c.LIVE_CONFIG_FILE = LIVE_CFG
        snap_file = Path(TMP) / f"snap_{c.utc_now_ms()}.json"
        # the account holds 0.078 PLTR that the engine did not open; this cycle's XYZ read succeeded
        snap_file.write_text(json.dumps({"raw": {"assetPositions": []}, "xyz_read_ok": True,
                                         "positions_by_coin": {"XYZ:PLTR": 0.078}}), encoding="utf-8")
        c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE = snap_file
        sender = object.__new__(c.SenderGateway)
        sender.cfg = SimpleNamespace(master_switch_now=lambda: True, send_mode_now=lambda: "ON")
        sender.ledger = SimpleNamespace(coin_net=lambda k: ledger_net)
        sender._audit_proof_block_reason = lambda: ""
        sender._manual_sleeves_for_coin = lambda coin: []
        return sender._pre_send_ownership_gate(make_intent(coin, lifecycle, before))

    def test_entry_copies_leader_into_own_sleeve_when_coin_is_known_external(self):
        ok, res = self.gate("XYZ:PLTR", "ENTRY", known=["XYZ:PLTR"])
        self.assertTrue(ok, f"entry must not be blocked by a known-external holding: {res}")

    def test_entry_still_blocked_when_coin_is_not_known_external(self):
        ok, res = self.gate("XYZ:PLTR", "ENTRY", known=[])
        self.assertFalse(ok)
        self.assertEqual(res["status"], "OWNERSHIP_GATE_UNEXPLAINED_EXCHANGE_POSITION")


if __name__ == "__main__":
    unittest.main()
