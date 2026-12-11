#!/usr/bin/env python3
"""ENTRY and ADD into an XYZ coin fail closed when this cycle's XYZ read did not succeed. Closes and reductions are
never blocked by this rule, and non-XYZ entries are unaffected.

Run: python -m pytest -q test_xyz_entry_fail_closed.py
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
TMP = tempfile.mkdtemp(prefix="xyz_entry_fail_closed_")
os.environ.update({"HL_LIVE_AUDIT_DIR": TMP, "HL_LIVE_ENV_FILE": os.path.join(TMP, "missing.env"), "HL_LIVE_WS_ENABLED": "0"})
import HL_Live_Copy_Service_Core as c  # noqa: E402

WALLET = "0x" + "a" * 40


def make_intent(coin, lifecycle, before=0.0):
    side = "BUY"
    fill = c.LeaderFill("fill-x", WALLET, coin, side, 100.0, 1.0, c.utc_now_ms(), "TEST")
    return c.Intent("intent-x", fill, side, 1.0, 100.0, "ON", "fixed", "ENTRY_ALLOWED", "",
                    f"sleeve:{WALLET}:{coin}", "position-x", "LONG", before, before, False, False,
                    c.utc_now_ms(), f"lifecycle={lifecycle}")


class XyzEntryFailClosedTest(unittest.TestCase):
    def gate(self, snapshot, intent, ledger_net=0.0):
        snap_file = Path(TMP) / f"snap_{c.utc_now_ms()}.json"
        snap_file.write_text(json.dumps(snapshot), encoding="utf-8")
        c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE = snap_file
        sender = object.__new__(c.SenderGateway)
        sender.cfg = SimpleNamespace(master_switch_now=lambda: True, send_mode_now=lambda: "ON")
        sender.ledger = SimpleNamespace(coin_net=lambda k: ledger_net)
        sender._audit_proof_block_reason = lambda: ""
        sender._manual_sleeves_for_coin = lambda coin: []
        return sender._pre_send_ownership_gate(intent)

    def stranded_snapshot(self, xyz_read_ok):
        # the account holds XYZ:PLTR, the engine's ledger holds nothing in it
        snap = {"raw": {"assetPositions": []}, "positions_by_coin": {"XYZ:PLTR": 5.0}}
        if xyz_read_ok is not None:
            snap["xyz_read_ok"] = xyz_read_ok
        return snap

    def test_entry_into_xyz_blocked_when_read_failed(self):
        ok, res = self.gate(self.stranded_snapshot(False), make_intent("XYZ:PLTR", "ENTRY"))
        self.assertFalse(ok)
        self.assertEqual(res["status"], "XYZ_READ_UNVERIFIED_ENTRY_BLOCKED")

    def test_add_into_xyz_blocked_when_read_missing(self):
        ok, res = self.gate(self.stranded_snapshot(None), make_intent("XYZ:PLTR", "ADD", before=1.0), ledger_net=1.0)
        self.assertFalse(ok)
        self.assertEqual(res["status"], "XYZ_READ_UNVERIFIED_ENTRY_BLOCKED")

    def test_reduce_and_exit_on_xyz_not_blocked_by_failed_read(self):
        for lc in ("REDUCE", "EXIT"):
            _, res = self.gate(self.stranded_snapshot(False), make_intent("XYZ:PLTR", lc, before=1.0), ledger_net=1.0)
            self.assertNotEqual(res.get("status"), "XYZ_READ_UNVERIFIED_ENTRY_BLOCKED", lc)

    def test_non_xyz_entry_unaffected_by_failed_read(self):
        snap = {"raw": {"assetPositions": []}, "positions_by_coin": {}, "xyz_read_ok": False}
        _, res = self.gate(snap, make_intent("BTC", "ENTRY"))
        self.assertNotEqual(res.get("status"), "XYZ_READ_UNVERIFIED_ENTRY_BLOCKED")

    def test_read_ok_behaviour_unchanged(self):
        # read succeeded: the XYZ entry is not blocked by the new rule; the existing unexplained-position rule applies
        ok, res = self.gate(self.stranded_snapshot(True), make_intent("XYZ:PLTR", "ENTRY"))
        self.assertFalse(ok)
        self.assertEqual(res["status"], "OWNERSHIP_GATE_UNEXPLAINED_EXCHANGE_POSITION")


if __name__ == "__main__":
    unittest.main()
