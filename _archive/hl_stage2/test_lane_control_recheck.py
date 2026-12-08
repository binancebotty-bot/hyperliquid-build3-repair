#!/usr/bin/env python3
"""Recheck every Global Control through named engine-behavior probes."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def test_lane_control_recheck():
    result = subprocess.run(
        [sys.executable, "test_core_network_and_global_controls.py"],
        cwd=HERE,
        env={**__import__("os").environ, "HL_ENABLE_LIVE_SEND": "0"},
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    required = (
        "G1_TOTAL_CAP_COUNTS_EVERY_DEX_FROM_EXCHANGE_PASS",
        "G2_ASSET_DIRECTIONAL_CAP_BLOCKS_PASS",
        "G3_WALLET_CAP_BLOCKS_PASS",
        "G4_BLOCKLIST_BLOCKS_ENTRY_PASS",
        "G5_ALLOWLIST_BLOCKS_OTHERS_PASS",
        "G6_MAX_ORDER_NOTIONAL_BLOCKS_PASS",
        "G10_EXPLICIT_ZERO_SLIPPAGE_STAYS_ZERO_PASS",
        "G13_CLOSE_THRESHOLD_CHANGES_ALERT_PASS",
    )
    for marker in required:
        assert marker in result.stdout, f"missing or failed behavior probe: {marker}\n{result.stdout}\n{result.stderr}"
