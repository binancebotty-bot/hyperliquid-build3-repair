"""Lane 6: unowned positions are clearly informational and left alone."""
import json
import os
import pathlib
import sys
import tempfile


def test_unowned_position_has_informational_provenance_label():
    archive = pathlib.Path(__file__).resolve().parent / "_archive" / "hl_stage2"
    audit = pathlib.Path(tempfile.mkdtemp(prefix="lane6_labels_"))
    os.environ["HL_LIVE_AUDIT_DIR"] = str(audit)
    os.environ["HL_LIVE_CONFIG_FILE"] = str(audit / "live_config.json")
    os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
    os.environ.setdefault("HL_LEADER_NETWORK", "mainnet")
    (audit / "live_config.json").write_text(
        json.dumps({"known_external_coins": ["XYZ:PLTR"], "wallets": {}}), encoding="utf-8"
    )
    (audit / "exchange_account_snapshot.json").write_text(
        json.dumps({"ok": True, "positions_by_coin": {"XYZ:PLTR": 0.078}}), encoding="utf-8"
    )
    sys.path.insert(0, str(archive))
    import HL_Copy_App_SSOT as ui

    rows = ui._build_real_copy_positions({}, {
        "available": True,
        "positions_by_coin": {"XYZ:PLTR": {
            "coin": "XYZ:PLTR", "signed_size": 0.078, "mark_px": 5.0, "entry_px": 5.0
        }},
    })
    orphan = [r for r in rows if r.get("row_type") == "ACCOUNT_LEVEL_ONLY" and r.get("coin") == "XYZ:PLTR"]
    assert len(orphan) == 1, rows
    assert orphan[0].get("severity") == "INFO", orphan[0]
    assert orphan[0].get("action_available") is False, orphan[0]
    assert orphan[0].get("state_label") == "Not opened by the engine — left alone (no adopt, no close)", orphan[0]
