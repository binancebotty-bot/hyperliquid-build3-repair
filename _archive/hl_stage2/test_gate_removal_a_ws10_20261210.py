#!/usr/bin/env python3
"""(a) Boss rule (checklist line 11): wallets beyond ten run on REST polling. The cycle gate TOO_MANY_ACTIVE_WALLETS
must not stop entries for them. Red-first: this fails while the gate is in the core source.
Run: python -m pytest -q test_gate_removal_a_ws10_20261210.py"""
import pathlib, unittest

SRC = pathlib.Path(__file__).resolve().parent / "HL_Live_Copy_Service_Core.py"


class TooManyActiveWalletsGateRemoved(unittest.TestCase):
    def test_no_cycle_gate_blocks_entries_for_wallets_beyond_ten(self):
        text = SRC.read_text(encoding="utf-8")
        self.assertNotIn("TOO_MANY_ACTIVE_WALLETS", text)
        # the 11th wallet is refused on the websocket only; REST polling covers every active leader by default
        self.assertIn('bval(os.getenv("HL_LIVE_POLL_ALL_ACTIVE"), True)', text)


if __name__ == "__main__":
    unittest.main()
