#!/usr/bin/env python3
"""Global Controls max_daily_loss_usd: wiring under the PRODUCTION default (HL_LIVE_GATES_ALERT_ONLY unset).

Rules (coordinator, 2026-12-10, Boss): 0 or blank = OFF and reads nothing. Above 0, once the 24 h
follower loss reaches the limit, ENTRY and ADD are blocked (never closes). Unreadable PnL while the
limit is set fails closed for ENTRY and ADD. Blocked leader entries stay loud through the missed-entry
CRITICAL row.

The older test_core_engine_gaps.py forces HL_LIVE_GATES_ALERT_ONLY=0, so it never exercised the default
path, where Gate 5 was downgraded to alert-only and unreadable PnL fell open. This file runs the default.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

FOLLOWER = "0x" + "c" * 40
LEADER = "0x" + "d" * 40


class _LiquidEverything(dict):
    def __init__(self):
        super().__init__({"_": 1.0})

    def get(self, key, default=None):
        return 1e12


class DailyLossWiringDefaultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Production default: the env var is NOT set. Gate 5 runs through bval(..., True).
        os.environ.pop("HL_LIVE_GATES_ALERT_ONLY", None)
        tmp = Path(tempfile.mkdtemp(prefix="dlwire_"))
        os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LEADER_NETWORK": "mainnet",
                           "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_ENV_FILE": str(tmp / "none.env")})
        import json as _json
        import time as _time
        import requests
        import HL_Live_Copy_Service_Core as c
        import _harness_dex_list  # noqa: F401  (no network to perpDexs)
        c._global_instance_lock_path = lambda: Path(tempfile.mkdtemp(prefix="gl_")) / "engine-global.lock"
        c.DAY_VOLUME_FETCHER = _LiquidEverything
        c.USER_WALLET = FOLLOWER
        d = c.load_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {})
        sid = str(d.get("snapshot_id") or "harness-seed") if isinstance(d, dict) else "harness-seed"
        if not (isinstance(d, dict) and d.get("snapshot_id")):
            c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {**(d if isinstance(d, dict) else {}), "snapshot_id": sid})
        c.COPY_POLL_STATE_FILE.write_text(_json.dumps({"last_exchange_snapshot_refresh_ms": int(_time.time() * 1000),
                                                       "last_exchange_snapshot_id": sid}))

        def offline(*a, **k):
            raise RuntimeError("offline test: no network")
        requests.post = offline
        c.requests.post = offline
        c.MIDS_FETCHER = lambda payload: [] if payload.get("type") == "perpDexs" else {"BTC": "100"}

        cls.c = c
        cls.tmp = tmp
        cls.pnl = {"rows": None, "reads": 0}

        def fetcher(payload):
            if payload.get("type") == "portfolio":
                cls.pnl["reads"] += 1
                if cls.pnl["rows"] is None:
                    raise RuntimeError("portfolio unavailable")
                return [["day", {"accountValueHistory": [], "pnlHistory": cls.pnl["rows"]}]]
            return {"assetPositions": []}
        c.EXPOSURE_FETCHER = fetcher

    def _config(self, gc):
        c = self.c
        c.atomic_write_json(c.LIVE_CONFIG_FILE, {
            "auto_send_enabled": False,
            "global_controls": dict(gc),
            "wallets": {LEADER: {"enabled": True, "mode": "LIVE", "copy_mode": "fixed", "fixed_notional": 1000}},
        })

    def _cycle_reason(self, gc, rows):
        c = self.c
        self._config(gc)
        self.pnl["rows"] = rows
        self.pnl["reads"] = 0
        core = c.LiveCopyCore(source_csv=self.tmp / "none.csv")
        core._daily_pnl = None
        saved = c._follower_dex_names
        c._follower_dex_names = lambda: set()  # isolate the loss gate from the builder DEX list
        try:
            core.run_cycle(use_source_csv=False)
        finally:
            c._follower_dex_names = saved
        return core._entry_sends_blocked_reason, self.pnl["reads"]

    def test_zero_limit_reads_nothing_and_adds_no_loss_reason(self):
        reason, reads = self._cycle_reason({"max_daily_loss_usd": 0}, None)
        self.assertEqual(reads, 0)
        self.assertNotIn(reason, {"DAILY_LOSS_LIMIT_REACHED", "DAILY_LOSS_UNREADABLE"})

    def test_breached_limit_blocks_entries_under_default(self):
        reason, _ = self._cycle_reason({"max_daily_loss_usd": 50}, [[0, "10"], [1, "-60"]])
        self.assertEqual(reason, "DAILY_LOSS_LIMIT_REACHED")

    def test_unreadable_pnl_fails_closed_under_default(self):
        # RED before the fix: Gate 5 is downgraded to alert-only and the entry proceeds.
        reason, _ = self._cycle_reason({"max_daily_loss_usd": 50}, None)
        self.assertEqual(reason, "DAILY_LOSS_UNREADABLE")

    def test_loss_under_limit_does_not_block(self):
        reason, _ = self._cycle_reason({"max_daily_loss_usd": 50}, [[0, "0"], [1, "-20"]])
        self.assertNotIn(reason, {"DAILY_LOSS_LIMIT_REACHED", "DAILY_LOSS_UNREADABLE"})

    def test_unreadable_reason_has_its_own_plain_label(self):
        # RED before the fix: the prefix map showed "DAILY_LOSS" text (limit reached) for an unreadable loss.
        import HL_Copy_App_SSOT as ui
        self.assertIn("could not be read", ui._plain_block_reason("DAILY_LOSS_UNREADABLE"))
        self.assertIn("limit was reached", ui._plain_block_reason("DAILY_LOSS_LIMIT_REACHED"))

    def test_loss_gate_only_blocks_entry_and_add_not_closes(self):
        # Source-level guard: the entry-block reason is applied only to ENTRY and ADD lifecycles.
        src = (HERE / "HL_Live_Copy_Service_Core.py").read_text(encoding="utf-8-sig")
        self.assertIn('if entry_block_reason and lifecycle in {"ENTRY", "ADD"}:', src)


if __name__ == "__main__":
    unittest.main()
