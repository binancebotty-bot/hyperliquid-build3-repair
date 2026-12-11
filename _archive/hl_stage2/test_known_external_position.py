"""A position the copy account holds that the engine did not open (listed as known-external in the live config)
is not an exchange/manual mismatch: it is shown as known and left alone. Run directly: python test_known_external_position.py"""
import os, sys, json, tempfile, pathlib, subprocess


def _run() -> int:
    audit = pathlib.Path(tempfile.mkdtemp(prefix="known_external_"))
    os.environ["HL_LIVE_AUDIT_DIR"] = str(audit)
    os.environ["HL_LIVE_CONFIG_FILE"] = str(audit / "live_config.json")  # never write the repo-local config
    os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
    os.environ.setdefault("HL_LEADER_NETWORK", "mainnet")
    here = pathlib.Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    import _test_isolation  # noqa: F401
    import HL_Live_Copy_Service_Core as m
    (audit / "exchange_account_snapshot.json").write_text(json.dumps({
        "ok": True, "fetched_at_ms": m.utc_now_ms(), "positions_by_coin": {"XYZ:PLTR": 0.078, "XYZ:ORCL": 0.058}}), encoding="utf-8")
    m.atomic_write_json(m.LIVE_CONFIG_FILE, {"known_external_coins": ["XYZ:PLTR", "XYZ:ORCL"], "wallets": {}, "global_controls": {}})
    status = m.build_live_integrity_status()
    mismatches = status.get("counts", {}).get("exchange_manual_mismatch", -1)
    ok = mismatches == 0
    print(("PASS" if ok else "FAIL") + ": known-external positions are not mismatches :: exchange_manual_mismatch=" + str(mismatches))
    # the engine opened part of PLTR (ledger 0.05, exchange 0.078): that drift must still be a mismatch
    m.atomic_write_json(m.MANUAL_LIVE_POSITIONS_FILE, {"by_wallet": {"0x6e88dc3708afc2b0032eeff625df78dcde1e741a": {"XYZ:PLTR": {"signed_size": 0.05, "coin": "XYZ:PLTR"}}}, "by_coin_net": {"XYZ:PLTR": {"signed_size": 0.05}}})
    drift = m.build_live_integrity_status().get("counts", {}).get("exchange_manual_mismatch", -1)
    ok2 = drift == 1
    print(("PASS" if ok2 else "FAIL") + ": engine-opened size in a listed coin still a mismatch :: exchange_manual_mismatch=" + str(drift))
    return 0 if (ok and ok2) else 1


def test_known_external_positions_are_not_mismatches():
    result = subprocess.run([sys.executable, __file__], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr


if __name__ == "__main__":
    sys.exit(_run())
