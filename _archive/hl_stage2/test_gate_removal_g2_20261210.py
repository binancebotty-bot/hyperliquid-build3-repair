#!/usr/bin/env python3
"""G2: the ownership-gate lag wait loop (truth refresh x3, sleeps up to 6 s) is removed. A gate decision is final: no
trade-time waiting for state to catch up (Boss 30 Oct: no patching around state). Red-first.
Run: python -m pytest -q test_gate_removal_g2_20261210.py"""
import pathlib, unittest

SRC = pathlib.Path(__file__).resolve().parent / "HL_Live_Copy_Service_Core.py"


class OwnershipGateHasNoLagWait(unittest.TestCase):
    def test_no_wait_loop_in_send_path(self):
        text = SRC.read_text(encoding="utf-8")
        self.assertNotIn("HL_LIVE_UNEXPLAINED_WAIT_SEC", text)
        self.assertNotIn("lag_statuses", text)


if __name__ == "__main__":
    unittest.main()
