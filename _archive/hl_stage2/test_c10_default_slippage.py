#!/usr/bin/env python3
"""C10 (slippage part): unset marketable slippage defaults to 0.2% (20 bps). Red-first: asserts the engine's real default.

Run (from _archive/hl_stage2):  HL_LIVE_ENV_FILE=/nonexistent python -u test_c10_default_slippage.py
"""
from __future__ import annotations

import os
import sys
import unittest

os.environ.setdefault("HL_LIVE_ENV_FILE", "/nonexistent")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import HL_Live_Copy_Service_Core as core  # noqa: E402


def _cm_with(gc: dict):
    cm = object.__new__(core.ConfigManager)
    cm.config = {"global_controls": dict(gc)}
    return cm


class DefaultSlippage(unittest.TestCase):
    def test_unset_defaults_to_20_bps(self):
        self.assertEqual(core.DEFAULT_SLIPPAGE_BPS, 20.0)
        self.assertEqual(_cm_with({}).marketable_bps(), 20.0)

    def test_explicit_zero_means_none_not_default(self):
        self.assertEqual(_cm_with({"marketable_bps": 0}).marketable_bps(), 0.0)

    def test_legacy_pct_field_is_converted(self):
        self.assertEqual(_cm_with({"marketable_slippage_pct": 0.2}).marketable_bps(), 20.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
