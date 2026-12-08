#!/usr/bin/env python3
"""C10 (stale-mid part): an entry is never priced from a follower mid older than 5 s.

The fixture AGES the cached mid for real (m["ms"] is set in the past) and stubs the network fetch to return
nothing, so the cache cannot refresh itself. A passing run therefore proves the engine treats the aged mid as none.

Run (from _archive/hl_stage2):  HL_LIVE_ENV_FILE=/nonexistent python -u test_c10_stale_mid.py
"""
from __future__ import annotations

import os
import sys
import unittest

os.environ.setdefault("HL_LIVE_ENV_FILE", "/nonexistent")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import HL_Live_Copy_Service_Core as core  # noqa: E402


class _NoNetwork:
    def post_many(self, *a, **k):
        return []  # a refresh would return nothing, so the cache must stay as it was


class StaleFollowerMid(unittest.TestCase):
    def setUp(self):
        self._saved = (dict(core._FOLLOWER_MIDS), core._XNET, core.follower_dex_scope)
        core.follower_dex_scope = lambda: [""]
        core._XNET = _NoNetwork()

    def tearDown(self):
        m = core._FOLLOWER_MIDS
        m.clear()
        m.update(self._saved[0])
        core._XNET = self._saved[1]
        core.follower_dex_scope = self._saved[2]

    def _age(self, age_ms: int):
        m = core._FOLLOWER_MIDS
        m.clear()
        m.update({"px": {"BTC": 100000.0}, "ms": core.utc_now_ms() - age_ms, "scope": [""]})

    def test_fresh_mid_is_used(self):
        self._age(1000)
        self.assertEqual(core.follower_mid("BTC"), 100000.0)

    def test_mid_older_than_5s_is_none(self):
        self._age(6000)
        self.assertEqual(core.follower_mid("BTC"), 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
