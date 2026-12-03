"""Lost-ledger case: the ENGINE opened a position (a send attempt filled for the coin), its ledger entry is then gone,
and the exchange still holds it. Some integrity signal must report it (exchange_manual_mismatch or
service_created_unledgered_positions). Run directly: python test_lost_ledger_detected.py"""
import os, sys, json, tempfile, pathlib, subprocess


def _run() -> int:
    audit = pathlib.Path(tempfile.mkdtemp(prefix="lost_ledger_"))
    os.environ["HL_LIVE_AUDIT_DIR"] = str(audit)
    os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
    os.environ.setdefault("HL_LEADER_NETWORK", "mainnet")
    here = pathlib.Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    import HL_Live_Copy_Service_Core as m
    (audit / "exchange_account_snapshot.json").write_text(json.dumps({"ok": True, "fetched_at_ms": m.utc_now_ms(), "positions_by_coin": {"XYZ:PLTR": 0.078}}), encoding="utf-8")
    m.atomic_write_json(m.LIVE_CONFIG_FILE, {"wallets": {}, "global_controls": {}})
    m.atomic_write_json(m.MANUAL_LIVE_POSITIONS_FILE, {"by_wallet": {}, "by_coin_net": {}})
    m.ensure_csv_header(m.SEND_ATTEMPTS_CSV, m.SEND_ATTEMPT_FIELDS)
    row = {f: "" for f in m.SEND_ATTEMPT_FIELDS}
    row.update({"created_at": m.utc_now_iso(), "created_at_ms": str(m.utc_now_ms()), "attempt_id": "lost-ledger-1", "intent_id": "i1",
                "leader_fill_id": "l1", "leader_wallet": "0x6e88dc3708afc2b0032eeff625df78dcde1e741a", "coin": "XYZ:PLTR", "side": "BUY",
                "status": "ORDER_FILLED", "exchange_order_id": "1", "terminal_state": "SEND_FILLED", "exchange_called": "True"})
    m.append_csv(m.SEND_ATTEMPTS_CSV, m.SEND_ATTEMPT_FIELDS, row)
    st = m.build_live_integrity_status()
    counts = st.get("counts", {})
    seen = counts.get("exchange_manual_mismatch", 0) + counts.get("service_created_unledgered_positions", 0)
    ok = seen >= 1
    print(("PASS" if ok else "FAIL") + ": lost-ledger position is reported :: exchange_manual_mismatch=" + str(counts.get("exchange_manual_mismatch")) + " service_created_unledgered_positions=" + str(counts.get("service_created_unledgered_positions")))
    return 0 if ok else 1


def test_lost_ledger_position_is_reported():
    result = subprocess.run([sys.executable, __file__], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr


if __name__ == "__main__":
    sys.exit(_run())
