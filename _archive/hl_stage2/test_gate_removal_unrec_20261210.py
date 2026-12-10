#!/usr/bin/env python3
"""Gut group UNREC (Boss 10 Dec 09:27Z, "gut it"): the UNRECOGNISED_HOLD reason prefix has no producer and no Boss rule.
Removing it leaves the unreadable-truth markers as they were. Red-first. Run: python -m pytest -q test_gate_removal_unrec_20261210.py"""
import pathlib, unittest

SRC = pathlib.Path(__file__).resolve().parent / "HL_Live_Copy_Service_Core.py"


class UnrecognisedHoldRemoved(unittest.TestCase):
    def test_no_unrecognised_hold_prefix(self):
        self.assertNotIn("UNRECOGNISED_HOLD", SRC.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
