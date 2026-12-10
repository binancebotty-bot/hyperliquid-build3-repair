#!/usr/bin/env python3
"""Gut group ADM (Boss 10 Dec 09:27Z, "gut it"): the wallet-admission hold path (WALLET_ADMISSION_HELD, its held-fill
deferral, and the per-intent admission hold) has no named Boss rule. A disabled wallet is a switch state handled by
_decision (BLOCKED_OFF); pre-enable history stays silent. Red-first. Run: python -m pytest -q test_gate_removal_adm_20261210.py"""
import pathlib, unittest

SRC = pathlib.Path(__file__).resolve().parent / "HL_Live_Copy_Service_Core.py"


class WalletAdmissionHoldRemoved(unittest.TestCase):
    def test_no_admission_hold_path(self):
        text = SRC.read_text(encoding="utf-8")
        for name in ("WALLET_ADMISSION_HELD", "_hold_wallet_admission", "_wallet_admission_holds_intent", "wallet_admission("):
            self.assertNotIn(name, text, name)


if __name__ == "__main__":
    unittest.main()
