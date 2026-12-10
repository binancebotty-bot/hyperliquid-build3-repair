#!/usr/bin/env python3
"""G4: blocked_locally duplicated the entry gates just to skip a prewarm. The duplicate is removed; the gates in _decision and
send_if_allowed are the only decisions. Red-first. Run: python -m pytest -q test_gate_removal_g4_20261210.py"""
import pathlib, unittest

SRC = pathlib.Path(__file__).resolve().parent / "HL_Live_Copy_Service_Core.py"


class BlockedLocallyDuplicateRemoved(unittest.TestCase):
    def test_no_duplicate_local_block_predicate(self):
        self.assertNotIn("blocked_locally", SRC.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
