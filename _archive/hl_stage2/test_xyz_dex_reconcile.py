"""XYZ-dex positions come from the exchange when it can be read: a stale fill-derived record entry (ORCL, closed on the
exchange) is not counted. If the exchange read fails, the old behaviour is kept and the integrity shows
'XYZ positions unverified'. Run directly: python test_xyz_dex_reconcile.py"""
import os, sys, json, tempfile, pathlib, subprocess


def _run() -> int:
    audit = pathlib.Path(tempfile.mkdtemp(prefix="xyz_dex_"))
    os.environ["HL_LIVE_AUDIT_DIR"] = str(audit)
    os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
    os.environ.setdefault("HL_LEADER_NETWORK", "mainnet")
    here = pathlib.Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    import HL_Live_Copy_Service_Core as m
    (audit / "exchange_account_snapshot.json").write_text(json.dumps({"ok": True, "fetched_at_ms": m.utc_now_ms(), "positions_by_coin": {}}), encoding="utf-8")
    (audit / "xyz_position_state.json").write_text(json.dumps({"positions_by_coin": {"XYZ:ORCL": {"signed_size": 0.058, "dir": "Open Long", "fill_size": 0.058}, "XYZ:PLTR": {"signed_size": 0.078, "dir": "Open Long", "fill_size": 0.078}}}), encoding="utf-8")
    m.atomic_write_json(m.LIVE_CONFIG_FILE, {"wallets": {}, "global_controls": {}})
    # 1) exchange readable: only PLTR is open on the exchange, the record's ORCL is stale
    m._fetch_xyz_dex_positions = lambda *a, **k: {"XYZ:PLTR": 0.078}
    st = m.build_live_integrity_status()
    ok1 = st.get("counts", {}).get("exchange_manual_mismatch", -1) == 0 and not any("unverified" in r for r in st.get("reasons", []))
    print(("PASS" if ok1 else "FAIL") + ": exchange XYZ read wins over the stale record :: mismatch=" + str(st.get("counts", {}).get("exchange_manual_mismatch")))
    # 2) exchange unreadable: keep the record and say so
    m._fetch_xyz_dex_positions = lambda *a, **k: None
    st2 = m.build_live_integrity_status()
    ok2 = st2.get("counts", {}).get("exchange_manual_mismatch", -1) >= 1 and any("unverified" in r for r in st2.get("reasons", []))
    print(("PASS" if ok2 else "FAIL") + ": unreadable XYZ read keeps the record and shows 'XYZ positions unverified'")
    # 3) empty record and ledger with unreadable exchange must not be GREEN
    (audit / "xyz_position_state.json").write_text(json.dumps({"positions_by_coin": {}}), encoding="utf-8")
    st3 = m.build_live_integrity_status()
    ok3 = st3.get("status") != "GREEN" and any("unverified" in r for r in st3.get("reasons", []))
    print(("PASS" if ok3 else "FAIL") + ": empty XYZ record with unreadable read is not GREEN :: risk=" + str(st3.get("status")))
    return 0 if (ok1 and ok2 and ok3) else 1


def test_xyz_dex_reconcile():
    result = subprocess.run([sys.executable, __file__], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr


if __name__ == "__main__":
    sys.exit(_run())
