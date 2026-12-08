"""The Reconciliation tab lists a known-external position plainly: coin, size, 'not opened by engine, left alone'.
Run directly: python test_known_external_recon_rows.py"""
import os, sys, json, tempfile, pathlib, subprocess


def _run() -> int:
    audit = pathlib.Path(tempfile.mkdtemp(prefix="known_recon_"))
    os.environ["HL_LIVE_AUDIT_DIR"] = str(audit)
    os.environ["HL_LIVE_CONFIG_FILE"] = str(audit / "live_config.json")  # D4: config path is explicit
    os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
    os.environ.setdefault("HL_LEADER_NETWORK", "mainnet")
    here = pathlib.Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    import HL_Copy_App_SSOT as u
    (audit / "live_config.json").write_text(json.dumps({"known_external_coins": ["XYZ:PLTR", "XYZ:ORCL"], "wallets": {}}), encoding="utf-8")
    (audit / "exchange_account_snapshot.json").write_text(json.dumps({"ok": True, "positions_by_coin": {"XYZ:PLTR": 0.078, "XYZ:ORCL": 0.058}}), encoding="utf-8")
    rows = u._build_manual_reconciliation_rows({}, {"positions_by_coin": {}, "available": True}, [])
    known = {r.get("coin"): r for r in rows if r.get("issue") == "KNOWN_EXTERNAL_NOT_OPENED_BY_ENGINE"}
    ok = set(known) == {"XYZ:PLTR", "XYZ:ORCL"} and "left alone" in str(known.get("XYZ:PLTR", {}).get("latest_error", ""))
    print(("PASS" if ok else "FAIL") + ": known-external positions are listed on the reconciliation tab :: rows=" + str(sorted(known)))
    return 0 if ok else 1


def test_known_external_positions_are_listed():
    result = subprocess.run([sys.executable, __file__], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr


if __name__ == "__main__":
    sys.exit(_run())
