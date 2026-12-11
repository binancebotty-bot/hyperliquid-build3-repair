#!/usr/bin/env python3
"""A copy-required ENTRY that the liquidation-parity check blocked (LIQ_PARITY_BLOCKED) is a valid, deliberate
safety block: it is classified VALID_BLOCKED_BY_LIQ_PARITY, is not ACTIVE_RED, and the send path's catch-all does
not also write a BLOCKED_SEND_UNCLASSIFIED row for it.

Run: python -m pytest -q test_liq_parity_class.py
"""
from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = tempfile.mkdtemp(prefix="liq_parity_class_")
os.environ.update({"HL_LIVE_AUDIT_DIR": TMP, "HL_LIVE_ENV_FILE": os.path.join(TMP, "missing.env"), "HL_LIVE_WS_ENABLED": "0"})
import HL_Live_Copy_Service_Core as c  # noqa: E402

WALLET = "0x80bcb08c54bbd5abb37528425b1f8ad2507c9b62"
INTENT = "605dc0720043a22a650fd515b188edcc"
RECON_FIELDS = ["created_at", "created_at_ms", "event", "status", "leader_wallet", "leader_fill_id", "intent_id",
                "copy_fill_id", "coin", "manual_net", "exchange_net", "action", "reject_category", "terminal_state",
                "notes"]


def _write(path, fields, rows):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def _state(tmp: Path, recon_rows):
    intents, recon = tmp / "order_intents.csv", tmp / "reconciliation.csv"
    sends, fills = tmp / "send_attempts.csv", tmp / "live_fills.csv"
    live_cfg = tmp / "live_config.json"
    live_cfg.write_text(json.dumps({"wallets": {WALLET: {"enabled": True, "mode": "LIVE"}}}), encoding="utf-8")
    now_ms = c.utc_now_ms()
    _write(intents, ["created_at", "created_at_ms", "intent_id", "leader_fill_id", "leader_wallet", "source", "coin",
                     "leader_side", "copy_side", "leader_price", "leader_size", "leader_notional", "copy_size",
                     "copy_notional", "decision", "notes"],
           [{"created_at": "2026-12-04T18:53:24+00:00", "created_at_ms": now_ms, "intent_id": INTENT,
             "leader_fill_id": "fill-1", "leader_wallet": WALLET, "source": "TEST", "coin": "NEAR",
             "leader_side": "B", "copy_side": "B", "leader_price": "3.1", "leader_size": "10",
             "leader_notional": "31", "copy_size": "3.8", "copy_notional": "12", "decision": "ENTRY_ALLOWED",
             "notes": "lifecycle=ENTRY"}])
    _write(recon, RECON_FIELDS, recon_rows)
    _write(sends, ["created_at", "created_at_ms", "attempt_id", "intent_id", "leader_fill_id", "leader_wallet",
                   "coin", "side", "order_type", "limit_price", "copy_size", "copy_notional", "reduce_only_sent",
                   "sleeve_id"], [])
    _write(fills, ["created_at", "created_at_ms", "coin"], [])
    c.ORDER_INTENTS_CSV, c.RECONCILIATION_CSV = intents, recon
    c.SEND_ATTEMPTS_CSV, c.LIVE_FILLS_CSV = sends, fills
    c.LIVE_CONFIG_FILE = live_cfg


def _liq_row():
    return {"created_at": "2026-12-04T18:53:24+00:00", "created_at_ms": c.utc_now_ms(), "event": "SEND_TERMINAL",
            "status": "LIQ_PARITY_BLOCKED", "leader_wallet": WALLET, "leader_fill_id": "fill-1", "intent_id": INTENT,
            "coin": "NEAR", "action": "NO_SEND_LIQ_PARITY", "reject_category": "LIQ_PARITY_BLOCK",
            "terminal_state": "LIQ_PARITY_BLOCKED", "notes": "follower liquidation 3.23077 is 2.56% from the mark"}


def _integrity(tmp: Path, recon_rows):
    _state(tmp, recon_rows)
    return c.build_live_integrity_status()["hard_copy_invariant"]


def test_liq_parity_block_is_valid_not_active_red(tmp_path):
    inv = _integrity(tmp_path, [_liq_row()])
    assert inv["counts"].get("ACTIVE_RED", 0) == 0, inv["active_red_rows"]
    assert inv["counts"].get("VALID_BLOCKED_BY_LIQ_PARITY", 0) == 1, inv["counts"]


def test_catch_all_skips_liq_parity_status():
    # LIQ_PARITY_BLOCKED already has its own terminal row, so the catch-all must not write BLOCKED_SEND_UNCLASSIFIED.
    assert c.send_block_needs_unclassified_terminal("LIQ_PARITY_BLOCKED") is False


def test_catch_all_still_catches_an_unknown_status():
    assert c.send_block_needs_unclassified_terminal("SOME_NEW_UNHANDLED_BLOCK") is True
