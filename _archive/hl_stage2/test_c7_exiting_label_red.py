#!/usr/bin/env python3
"""C7 archived wallets with live positions are visibly exiting."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import HL_Copy_App_SSOT as ui

RESULTS = []
RETIRED = "0x" + "a" * 40
RETIRED_FLAT = "0x" + "b" * 40
ACTIVE = "0x" + "c" * 40


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if detail and not cond else ""))


def main():
    config = {
        "wallets": {ACTIVE: {"mode": "LIVE", "enabled": True}},
        "archived_wallets": {
            RETIRED: {"mode": "OFF", "enabled": False, "archived_at": "2026-12-08T00:00:00Z"},
            RETIRED_FLAT: {"mode": "OFF", "enabled": False, "archived_at": "2026-12-08T00:00:00Z"},
        },
    }
    manual = {"by_wallet": {
        RETIRED: {"BTC": {"signed_size": 0.25, "avg_entry_px": 50000}},
        RETIRED_FLAT: {"BTC": {"signed_size": 0, "avg_entry_px": 0}},
    }}
    rows = ui._build_live_wallet_rows(config, [], [], manual, {}, {"wallets": {}}, {}, live_fills=[])
    by_wallet = {r["wallet"].lower(): r for r in rows}
    retired_row = by_wallet.get(RETIRED, {})
    flat_row = by_wallet.get(RETIRED_FLAT, {})
    active_row = by_wallet.get(ACTIVE, {})
    check("RETIRED_OPEN_POSITION_ROW_PRESENT", bool(retired_row), str(retired_row))
    check("RETIRED_OPEN_POSITION_LABELLED_EXITING", "exiting" in str(retired_row.get("mode_label", "")).lower(), str(retired_row.get("mode_label")))
    check("RETIRED_FLAT_NOT_LABELLED_EXITING", "exiting" not in str(flat_row.get("mode_label", "")).lower(), str(flat_row.get("mode_label")))
    check("ACTIVE_WALLET_NOT_LABELLED_EXITING", "exiting" not in str(active_row.get("mode_label", "")).lower(), str(active_row.get("mode_label")))
    failed = sum(not ok for _, ok in RESULTS)
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), failed))
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
