"""Red-first wiring test: the converge close in build() must be capped by the exchange net (close_cap), not only the sleeve.

Incident: sleeve 0xa1d4 LIT read -20 while the exchange held -15; a BUY 20 converge/exit overshot by 5.
"""
import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


class ConvergeCloseWired(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(HERE, "HL_Live_Copy_Service_Core.py"), encoding="utf-8") as fh:
            self.src = fh.read()
        start = self.src.index("    def build(self, fill: LeaderFill) -> Intent:")
        end = self.src.index("\n    def ", start + 10)
        self.build_src = self.src[start:end]

    def test_converge_branch_uses_exchange_net_cap(self):
        branch = re.search(r"if lifecycle == \"EXIT\" and \(fill\.raw or \{\}\)\.get\(\"converge_reason\"\).*?\n        elif ",
                           self.build_src, re.S)
        self.assertIsNotNone(branch, "converge branch not found in build()")
        self.assertIn("capped_close_size(", branch.group(0),
                      "converge close must be capped by the exchange net via close_cap.capped_close_size")

    def test_capped_close_size_is_imported_into_core(self):
        self.assertRegex(self.src, r"from close_cap import[^\n]*capped_close_size")


if __name__ == "__main__":
    unittest.main()
