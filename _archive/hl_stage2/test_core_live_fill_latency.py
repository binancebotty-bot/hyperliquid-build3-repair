#!/usr/bin/env python3
"""Latency audit (2026-12-06): every live_fills row carries the leader fill's own timestamp, so the leader-fill to
our-ledger latency can be measured per row. Pure columns: no sizing, no send path, no network.

L  LIVE_FILL_FIELDS has the leader timing columns, and the old columns keep their names and order.
T  leader_timing_columns() copies the leader fill timestamp and websocket receipt and computes the lag, and
   is blank (never a guessed value) for a fill without a leader timestamp.

Run: python test_core_live_fill_latency.py   # RESULT:: markers, exit 0/1. No network, no orders.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.setdefault("HL_LIVE_AUDIT_DIR", str(HERE / "_tmp_latency_audit"))
RESULTS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if (detail and not cond) else ""))


def main() -> int:
    import HL_Live_Copy_Service_Core as core

    old = ["created_at", "created_at_ms", "copy_fill_id", "intent_id", "leader_fill_id", "leader_wallet",
           "sleeve_id", "position_id", "coin", "side", "fill_price", "fill_size", "fill_notional",
           "fee", "source", "exchange_hash", "exchange_order_id", "ledger_action", "wallet_position_before",
           "wallet_position_after", "coin_net_after", "notes"]
    fields = list(core.LIVE_FILL_FIELDS)
    check("L1_old_columns_kept_in_order", fields[:len(old)] == old)
    for col in ("leader_fill_timestamp_ms", "leader_ws_received_ms", "live_fill_written_ms", "leader_to_live_fill_ms"):
        check(f"L2_column_{col}", col in fields)

    helper = getattr(core, "leader_timing_columns", None)
    check("T0_helper_exists", callable(helper))
    if not callable(helper):
        return finish()

    fill = core.LeaderFill("lf1", "0x" + "a" * 40, "BTC", "BUY", 100.0, 1.0, 1_000_000, "WS_CAPTURED", 1_000_400, {})
    cols = helper(fill, 1_002_000)
    check("T1_leader_timestamp_copied", str(cols.get("leader_fill_timestamp_ms")) == "1000000", str(cols))
    check("T2_ws_receipt_copied", str(cols.get("leader_ws_received_ms")) == "1000400", str(cols))
    check("T3_lag_computed", str(cols.get("leader_to_live_fill_ms")) == "2000", str(cols))

    blank = core.LeaderFill("lf2", "0x" + "a" * 40, "BTC", "BUY", 100.0, 1.0, 0, "POLL", 0, {})
    cols2 = helper(blank, 1_002_000)
    check("T4_no_timestamp_gives_blank_lag", cols2.get("leader_to_live_fill_ms") in ("", None), str(cols2))
    return finish()


def finish() -> int:
    failed = [n for n, ok in RESULTS if not ok]
    print("RESULT::SUMMARY_%s passed=%d failed=%d" % ("PASS" if not failed else "FAIL", len(RESULTS) - len(failed), len(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
