"""Independent regression: exchange-held XYZ absent from records must mismatch."""
import json, os, pathlib, sys, tempfile

def test_exchange_xyz_missing_record_is_visible():
    audit = pathlib.Path(tempfile.mkdtemp(prefix="xyz_lost_review_"))
    os.environ["HL_LIVE_AUDIT_DIR"] = str(audit)
    os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
    os.environ.setdefault("HL_LEADER_NETWORK", "mainnet")
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import HL_Live_Copy_Service_Core as m
    (audit / "exchange_account_snapshot.json").write_text(json.dumps({"ok": True, "fetched_at_ms": m.utc_now_ms(), "positions_by_coin": {}}), encoding="utf-8")
    (audit / "xyz_position_state.json").write_text(json.dumps({"positions_by_coin": {}}), encoding="utf-8")
    m.atomic_write_json(m.LIVE_CONFIG_FILE, {"wallets": {}, "global_controls": {}})
    m._fetch_xyz_dex_positions = lambda *a, **k: {"XYZ:ORCL": 0.058}
    st = m.build_live_integrity_status()
    count = st.get("counts", {}).get("exchange_manual_mismatch", -1)
    assert count >= 1, f"exchange-held XYZ missing from record was silently absorbed: {st}"
    print(f"PASS: missing-record exchange XYZ flagged; mismatch={count}")

if __name__ == "__main__":
    test_exchange_xyz_missing_record_is_visible()
