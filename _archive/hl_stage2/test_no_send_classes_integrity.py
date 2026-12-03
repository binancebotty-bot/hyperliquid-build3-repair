"""No-send intents get their proven class, not UNCLASSIFIED or red:
 - SYMBOL_UNAVAILABLE, no send attempt -> VALID_EXCLUDED_SYMBOL_UNAVAILABLE.
 - BELOW_MIN_NOTIONAL ENTRY, no send attempt -> VALID_BLOCKED_BY_MIN_NOTIONAL (decided before any send).
Run directly: python test_no_send_classes_integrity.py"""
import os, sys, tempfile, pathlib, subprocess


def _run() -> int:
    audit = pathlib.Path(tempfile.mkdtemp(prefix="nosend_cls_"))
    os.environ["HL_LIVE_AUDIT_DIR"] = str(audit)
    os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
    os.environ.setdefault("HL_LEADER_NETWORK", "mainnet")
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import HL_Live_Copy_Service_Core as m

    def intent(intent_id: str, coin: str, decision: str) -> dict:
        return {
            "created_at": "2026-12-03T04:46:31.475868+00:00",
            "created_at_ms": str(m.utc_now_ms()),
            "intent_id": intent_id,
            "leader_wallet": "0x06ee56c1682ee8a6b504a0ebef23ec27766449e0",
            "coin": coin,
            "decision": decision,
            "reason": decision.lower(),
            "notes": "LIFECYCLE=ENTRY",
        }

    wallet = "0x06ee56c1682ee8a6b504a0ebef23ec27766449e0"
    m.atomic_write_json(m.LIVE_CONFIG_FILE, {"wallets": {wallet: {"enabled": True, "mode": "LIVE", "copy_mode": "proportional"}}, "global_controls": {}})
    (audit / "exchange_account_snapshot.json").write_text('{"ok": true, "fetched_at_ms": %d, "positions_by_coin": {}}' % m.utc_now_ms(), encoding="utf-8")
    m._fetch_xyz_dex_positions = lambda *a, **k: {}
    m.append_csv(m.ORDER_INTENTS_CSV, m.ORDER_INTENT_FIELDS, intent("sym01", "BOGUS", "SYMBOL_UNAVAILABLE"))
    m.append_csv(m.ORDER_INTENTS_CSV, m.ORDER_INTENT_FIELDS, intent("min01", "SOL", "BELOW_MIN_NOTIONAL"))
    # a send attempt on a below-minimum intent is not a no-send: it must keep its red class
    m.append_csv(m.ORDER_INTENTS_CSV, m.ORDER_INTENT_FIELDS, intent("sendred", "ETH", "BELOW_MIN_NOTIONAL"))
    m.append_csv(m.SEND_ATTEMPTS_CSV, m.SEND_ATTEMPT_FIELDS, {"created_at": "2026-12-03T04:50:00+00:00", "created_at_ms": str(m.utc_now_ms()), "intent_id": "sendred", "status": "SEND_ATTEMPTED", "terminal_state": "", "coin": "ETH", "leader_wallet": "0x06ee56c1682ee8a6b504a0ebef23ec27766449e0"})

    hard = m.build_live_integrity_status().get("hard_copy_invariant", {})
    hc = hard.get("counts", {})
    checks = [
        ("both intents were read (non-vacuous)", hard.get("live_wallet_intents_checked", 0) >= 2),
        ("SYMBOL_UNAVAILABLE no-send is VALID_EXCLUDED_SYMBOL_UNAVAILABLE", hc.get("VALID_EXCLUDED_SYMBOL_UNAVAILABLE", 0) == 1),
        ("BELOW_MIN_NOTIONAL ENTRY no-send is VALID_BLOCKED_BY_MIN_NOTIONAL", hc.get("VALID_BLOCKED_BY_MIN_NOTIONAL", 0) == 1),
        ("no UNCLASSIFIED rows left", hc.get("UNCLASSIFIED", 0) == 0),
        ("send-attempt row keeps its red class (ACTIVE_RED), not a no-send class", hc.get("ACTIVE_RED", 0) == 1 and hc.get("VALID_BLOCKED_BY_MIN_NOTIONAL", 0) == 1),
    ]
    for label, ok in checks:
        print(("PASS" if ok else "FAIL") + ": " + label + " :: counts=" + str({k: hc.get(k) for k in ("VALID_EXCLUDED_SYMBOL_UNAVAILABLE", "VALID_BLOCKED_BY_MIN_NOTIONAL", "UNCLASSIFIED")}))
    return 0 if all(ok for _, ok in checks) else 1


def test_no_send_classes_integrity():
    result = subprocess.run([sys.executable, __file__], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr


if __name__ == "__main__":
    sys.exit(_run())
