#!/usr/bin/env python3
"""Regression test for wallet visibility with CONFIG CONFLICT exception.

Rules:
- Ordinary OFF flat (mode=OFF, no open positions, not archived) -> HIDDEN
- Archived flat (archived, no open positions) -> HIDDEN
- Active LIVE/CLO flat (mode=LIVE/CLO, no open positions, not archived) -> VISIBLE
- Any wallet with real open positions (including archived) -> VISIBLE (archived shows "Exiting")
- Non-retired LIVE/CLO with explicit enabled=false (CONFIG CONFLICT) -> VISIBLE with warning/repair controls
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import HL_Copy_App_SSOT as ui

RESULTS = []

# Wallet addresses
ACTIVE_LIVE_FLAT = "0x" + "a" * 40
ACTIVE_LIVE_OPEN = "0x" + "b" * 40
ACTIVE_CLO_FLAT = "0x" + "c" * 40
ACTIVE_CLO_OPEN = "0x" + "d" * 40
ACTIVE_OFF_FLAT = "0x" + "e" * 40
ACTIVE_OFF_OPEN = "0x" + "f" * 40
ACTIVE_LIVE_CONFLICT = "0x" + "1" * 40  # LIVE mode, explicit enabled=false
ACTIVE_CLO_CONFLICT = "0x" + "2" * 40   # CLO mode, explicit enabled=false

ARCHIVED_LIVE_FLAT = "0x" + "3" * 40
ARCHIVED_LIVE_OPEN = "0x" + "4" * 40
ARCHIVED_CLO_FLAT = "0x" + "5" * 40
ARCHIVED_CLO_OPEN = "0x" + "6" * 40
ARCHIVED_OFF_FLAT = "0x" + "7" * 40
ARCHIVED_OFF_OPEN = "0x" + "8" * 40


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond)))
    status = "PASS" if cond else "FAIL"
    suffix = f" | {detail}" if (detail and not cond) else ""
    print(f"RESULT::{name}_{status}{suffix}")


def main() -> int:
    config = {
        "wallets": {
            ACTIVE_LIVE_FLAT: {"mode": "LIVE", "enabled": True},
            ACTIVE_LIVE_OPEN: {"mode": "LIVE", "enabled": True},
            ACTIVE_CLO_FLAT: {"mode": "CLO", "enabled": True},
            ACTIVE_CLO_OPEN: {"mode": "CLO", "enabled": True},
            ACTIVE_OFF_FLAT: {"mode": "OFF", "enabled": False},
            ACTIVE_OFF_OPEN: {"mode": "OFF", "enabled": False},
            ACTIVE_LIVE_CONFLICT: {"mode": "LIVE", "enabled": False},  # explicit enabled=false -> CONFIG CONFLICT
            ACTIVE_CLO_CONFLICT: {"mode": "CLO", "enabled": False},   # explicit enabled=false -> CONFIG CONFLICT
        },
        "archived_wallets": {
            ARCHIVED_LIVE_FLAT: {"mode": "LIVE", "enabled": True, "archived_at": "2026-12-08T00:00:00Z"},
            ARCHIVED_LIVE_OPEN: {"mode": "LIVE", "enabled": True, "archived_at": "2026-12-08T00:00:00Z"},
            ARCHIVED_CLO_FLAT: {"mode": "CLO", "enabled": True, "archived_at": "2026-12-08T00:00:00Z"},
            ARCHIVED_CLO_OPEN: {"mode": "CLO", "enabled": True, "archived_at": "2026-12-08T00:00:00Z"},
            ARCHIVED_OFF_FLAT: {"mode": "OFF", "enabled": False, "archived_at": "2026-12-08T00:00:00Z"},
            ARCHIVED_OFF_OPEN: {"mode": "OFF", "enabled": False, "archived_at": "2026-12-08T00:00:00Z"},
        },
    }
    manual = {"by_wallet": {
        ACTIVE_LIVE_OPEN: {"BTC": {"signed_size": 0.25, "avg_entry_px": 50000}},
        ACTIVE_CLO_OPEN: {"ETH": {"signed_size": -0.1, "avg_entry_px": 3000}},
        ACTIVE_OFF_OPEN: {"SOL": {"signed_size": 1.0, "avg_entry_px": 100}},
        ACTIVE_LIVE_CONFLICT: {},  # no open positions - conflict but flat
        ACTIVE_CLO_CONFLICT: {},   # no open positions - conflict but flat
        ARCHIVED_LIVE_OPEN: {"BTC": {"signed_size": 0.5, "avg_entry_px": 50000}},
        ARCHIVED_CLO_OPEN: {"ETH": {"signed_size": -0.2, "avg_entry_px": 3000}},
        ARCHIVED_OFF_OPEN: {"SOL": {"signed_size": 2.0, "avg_entry_px": 100}},
        # ARCHIVED_LIVE_FLAT, ARCHIVED_CLO_FLAT, ARCHIVED_OFF_FLAT have no open positions
    }}

    rows = ui._build_live_wallet_rows(config, [], [], manual, {}, {"wallets": {}}, {}, live_fills=[])
    by_wallet = {r["wallet"].lower(): r for r in rows}

    # === VISIBILITY CHECKS ===

    # Active LIVE flat - should be VISIBLE
    r = by_wallet.get(ACTIVE_LIVE_FLAT.lower())
    check("VISIBLE_ACTIVE_LIVE_FLAT", r is not None, f"missing: {ACTIVE_LIVE_FLAT}")

    # Active LIVE with open positions - should be VISIBLE
    r = by_wallet.get(ACTIVE_LIVE_OPEN.lower())
    check("VISIBLE_ACTIVE_LIVE_OPEN", r is not None, f"missing: {ACTIVE_LIVE_OPEN}")

    # Active CLO flat - should be VISIBLE
    r = by_wallet.get(ACTIVE_CLO_FLAT.lower())
    check("VISIBLE_ACTIVE_CLO_FLAT", r is not None, f"missing: {ACTIVE_CLO_FLAT}")

    # Active CLO with open positions - should be VISIBLE
    r = by_wallet.get(ACTIVE_CLO_OPEN.lower())
    check("VISIBLE_ACTIVE_CLO_OPEN", r is not None, f"missing: {ACTIVE_CLO_OPEN}")

    # Active OFF flat - should be HIDDEN
    r = by_wallet.get(ACTIVE_OFF_FLAT.lower())
    check("HIDDEN_ACTIVE_OFF_FLAT", r is None, f"unexpected row: {r}")

    # Active OFF with open positions - should be VISIBLE (has real open sleeve)
    r = by_wallet.get(ACTIVE_OFF_OPEN.lower())
    check("VISIBLE_ACTIVE_OFF_OPEN", r is not None, f"missing: {ACTIVE_OFF_OPEN}")

    # Active LIVE CONFLICT (explicit enabled=false, flat) - should be VISIBLE with CONFIG CONFLICT
    # mode_label shows "Off" because service_eligible=False, but eligibility shows "CONFIG CONFLICT"
    r = by_wallet.get(ACTIVE_LIVE_CONFLICT.lower())
    check("VISIBLE_ACTIVE_LIVE_CONFLICT_FLAT", r is not None, f"missing: {ACTIVE_LIVE_CONFLICT}")
    if r:
        check("CONFLICT_ACTIVE_LIVE_ELIGIBILITY", r.get("eligibility") == "CONFIG CONFLICT", f"eligibility={r.get('eligibility')}")
        check("CONFLICT_ACTIVE_LIVE_MODE_LABEL", r.get("mode_label") == "Off", f"mode_label={r.get('mode_label')}")
        check("CONFLICT_ACTIVE_LIVE_ENABLED_FALSE", r.get("enabled") is False, f"enabled={r.get('enabled')}")
        check("CONFLICT_ACTIVE_LIVE_SERVICE_INELIGIBLE", r.get("service_eligible") is False, f"service_eligible={r.get('service_eligible')}")
        check("CONFLICT_ACTIVE_LIVE_REASON", r.get("service_eligibility_reason") == "CONFIG_CONFLICT_MODE_ENABLED_FALSE", f"reason={r.get('service_eligibility_reason')}")

    # Active CLO CONFLICT (explicit enabled=false, flat) - should be VISIBLE with CONFIG CONFLICT
    # mode_label shows "Off" because service_eligible=False, but eligibility shows "CONFIG CONFLICT"
    r = by_wallet.get(ACTIVE_CLO_CONFLICT.lower())
    check("VISIBLE_ACTIVE_CLO_CONFLICT_FLAT", r is not None, f"missing: {ACTIVE_CLO_CONFLICT}")
    if r:
        check("CONFLICT_ACTIVE_CLO_ELIGIBILITY", r.get("eligibility") == "CONFIG CONFLICT", f"eligibility={r.get('eligibility')}")
        check("CONFLICT_ACTIVE_CLO_MODE_LABEL", r.get("mode_label") == "Off", f"mode_label={r.get('mode_label')}")
        check("CONFLICT_ACTIVE_CLO_ENABLED_FALSE", r.get("enabled") is False, f"enabled={r.get('enabled')}")
        check("CONFLICT_ACTIVE_CLO_SERVICE_INELIGIBLE", r.get("service_eligible") is False, f"service_eligible={r.get('service_eligible')}")
        check("CONFLICT_ACTIVE_CLO_REASON", r.get("service_eligibility_reason") == "CONFIG_CONFLICT_MODE_ENABLED_FALSE", f"reason={r.get('service_eligibility_reason')}")

    # Archived LIVE flat - should be HIDDEN
    r = by_wallet.get(ARCHIVED_LIVE_FLAT.lower())
    check("HIDDEN_ARCHIVED_LIVE_FLAT", r is None, f"unexpected row: {r}")

    # Archived LIVE with open positions - should be VISIBLE, labelled "Exiting"
    r = by_wallet.get(ARCHIVED_LIVE_OPEN.lower())
    check("VISIBLE_ARCHIVED_LIVE_OPEN", r is not None, f"missing: {ARCHIVED_LIVE_OPEN}")
    if r:
        check("ARCHIVED_LIVE_OPEN_LABEL_EXITING", r.get("mode_label") == "Exiting", f"mode_label={r.get('mode_label')}")

    # Archived CLO flat - should be HIDDEN
    r = by_wallet.get(ARCHIVED_CLO_FLAT.lower())
    check("HIDDEN_ARCHIVED_CLO_FLAT", r is None, f"unexpected row: {r}")

    # Archived CLO with open positions - should be VISIBLE, labelled "Exiting"
    r = by_wallet.get(ARCHIVED_CLO_OPEN.lower())
    check("VISIBLE_ARCHIVED_CLO_OPEN", r is not None, f"missing: {ARCHIVED_CLO_OPEN}")
    if r:
        check("ARCHIVED_CLO_OPEN_LABEL_EXITING", r.get("mode_label") == "Exiting", f"mode_label={r.get('mode_label')}")

    # Archived OFF flat - should be HIDDEN
    r = by_wallet.get(ARCHIVED_OFF_FLAT.lower())
    check("HIDDEN_ARCHIVED_OFF_FLAT", r is None, f"unexpected row: {r}")

    # Archived OFF with open positions - should be VISIBLE, labelled "Exiting"
    r = by_wallet.get(ARCHIVED_OFF_OPEN.lower())
    check("VISIBLE_ARCHIVED_OFF_OPEN", r is not None, f"missing: {ARCHIVED_OFF_OPEN}")
    if r:
        check("ARCHIVED_OFF_OPEN_LABEL_EXITING", r.get("mode_label") == "Exiting", f"mode_label={r.get('mode_label')}")

    # === TOTALS UNCHANGED CHECK ===
    # The totals (live_wallets, clo_wallets, off_wallets) in the banner should count ALL configured wallets,
    # not just visible ones. This test doesn't check banner totals directly but ensures _build_live_wallet_rows
    # doesn't mutate config.
    active_live_count = sum(1 for w, cfg in config["wallets"].items() if isinstance(cfg, dict) and str(cfg.get("mode", "")).upper() == "LIVE")
    active_clo_count = sum(1 for w, cfg in config["wallets"].items() if isinstance(cfg, dict) and str(cfg.get("mode", "")).upper() == "CLO")
    active_off_count = sum(1 for w, cfg in config["wallets"].items() if isinstance(cfg, dict) and str(cfg.get("mode", "")).upper() == "OFF")
    check("CONFIG_UNMUTATED_LIVE_COUNT", active_live_count == 3, f"expected 3 live wallets in config, got {active_live_count}")
    check("CONFIG_UNMUTATED_CLO_COUNT", active_clo_count == 3, f"expected 3 clo wallets in config, got {active_clo_count}")
    check("CONFIG_UNMUTATED_OFF_COUNT", active_off_count == 2, f"expected 2 off wallets in config, got {active_off_count}")

    failed = sum(not ok for _, ok in RESULTS)
    print(f"TOTAL={len(RESULTS)} FAILED={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
