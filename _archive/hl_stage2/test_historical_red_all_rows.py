"""Red test: the integrity status must carry every historical unresolved active red row, not only the last 25.

integrity_clear.py reads historical_unresolved_active_red_rows_all so the Clear control can list all historical reds.
Without the key the UI falls back to the last 25 rows only. Run: python -m unittest test_historical_red_all_rows
"""
import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


class HistoricalRedAllRows(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(HERE, "HL_Live_Copy_Service_Core.py"), encoding="utf-8-sig") as fh:
            self.src = fh.read()

    def test_hard_copy_invariant_exposes_all_historical_rows(self):
        self.assertRegex(self.src, r'"historical_unresolved_active_red_rows_all":\s*historical_unresolved_active_red\s*,',
                         "hard_copy_invariant must expose the full historical list under *_rows_all")

    def test_all_rows_key_is_not_truncated(self):
        self.assertNotRegex(self.src, r'"historical_unresolved_active_red_rows_all":\s*historical_unresolved_active_red\[',
                            "the *_rows_all key must not be a slice")


if __name__ == "__main__":
    unittest.main()
