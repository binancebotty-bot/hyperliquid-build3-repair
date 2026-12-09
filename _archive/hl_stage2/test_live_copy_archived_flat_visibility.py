from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Copy_App_SSOT as ui


def test_archived_flat_wallet_is_not_rendered():
    archived = "0x" + "a" * 40
    enabled_flat = "0x" + "b" * 40
    config = {
        "wallets": {enabled_flat: {"mode": "LIVE", "enabled": True}},
        "archived_wallets": {archived: {"mode": "OFF", "enabled": False, "archived_at": "2026-12-08T00:00:00Z"}},
    }
    positions = {"by_wallet": {
        archived: {"BTC": {"signed_size": 0, "avg_entry_px": 0}},
        enabled_flat: {"BTC": {"signed_size": 0, "avg_entry_px": 0}},
    }}

    rows = ui._build_live_wallet_rows(config, [], [], positions, {}, {"wallets": {}}, {}, live_fills=[])
    visible = {row["wallet"].lower() for row in rows}

    assert archived not in visible, f"archived flat wallet leaked into table: {visible}"
    assert enabled_flat in visible, "enabled flat wallet should remain visible"
    print("RESULT::ARCHIVED_FLAT_HIDDEN_PASS")
    print("TOTAL=1 FAILED=0")


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
