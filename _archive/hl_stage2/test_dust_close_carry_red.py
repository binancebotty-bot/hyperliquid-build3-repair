"""Dust closes stay held when the leader's own sleeve is non-flat."""
import os, sys, tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="dust_close_carry_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0",
    "HL_LIVE_HOT_SEND_WORKERS": "1", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
    "HL_LIVE_MISSED_ENTRY_RULE": "1", "HL_LIVE_HL_PRIVATE_KEY": "test-stub-key",
    "HL_LIVE_DUST_CLOSE_ATTEMPT": "1",
})
import HL_Live_Copy_Service_Core as c
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from fills_fixture import install_sleeve_owned  # test double: sleeve treated as fill-proven (see fills_fixture.py)
install_sleeve_owned(c)
c.HLAccount = type("StubAccount", (), {"from_key": staticmethod(lambda key: object())})
c.HLExchange = lambda *a, **k: object()
c.HL_SDK_IMPORT_ERROR = None

RESULTS = []
def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print("RESULT::%s_%s" % (name, "PASS" if ok else "FAIL"))
    if detail:
        print("DETAIL::%s" % detail)

LEADER = "0xa1d4fc32f21d9d77a4c20a6ac4b748815912c07c"
OTHER = "0x" + "b" * 40
RESOLVED_BTC = {"ok": True, "sdk_coin": "BTC", "raw_coin": "BTC", "sz_decimals": 5,
                "price_max_decimals": 1, "perp_dexs": [""], "sdk_order_compatible": True,
                "min_order_value_usd": 10.0, "min_size": 0.00001, "status": "OK"}
EXCHANGE_NET = 0.00493

def gateway(sleeve_size=-0.00075):
    led = c.ManualLedger(path=tmp / ("ledger_%d.json" % len(RESULTS)))
    led.sleeve(LEADER, "BTC")["signed_size"] = sleeve_size
    led.sleeve(OTHER, "BTC")["signed_size"] = 0.00544
    led._recompute_net(led.data)
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    gw._resolve_coin = lambda coin: dict(RESOLVED_BTC)
    gw._get_exchange_client = lambda *a, **k: object()
    gw._exchange_client_has_symbol = lambda *a, **k: True
    gw._validate_final_wire_order = lambda *a, **k: (True, {})
    gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
    gw._exchange_client_for_coin = lambda coin: (object(), "BTC")
    gw._pre_send_ownership_gate = lambda intent: (True, {})
    gw._fresh_exchange_net = lambda coin: EXCHANGE_NET
    gw._persisted_exchange_positions = lambda: ({"BTC": EXCHANGE_NET}, "")
    gw._begin_pending_send = lambda *a, **k: None
    gw.cfg.marketable_bps = lambda: 25.0
    gw.cfg.max_close_adverse_diff_pct = lambda: 0.0
    gw.cfg.min_notional = lambda: 10.0
    gw.cfg.max_order_notional = lambda: 0.0
    audit_rows = []
    gw.audit.append_reconciliation = lambda event, status, **kw: audit_rows.append((event, status, kw))
    gw.test_audit_rows = audit_rows
    return gw

def intent(size=2.1e-7):
    fill = c.LeaderFill("dust-close", LEADER, "BTC", "BUY", 90000.0, size,
                        c.utc_now_ms(), "TEST")
    return c.Intent("dust-intent", fill, "BUY", size, 90000.0 * size, "LIVE", "fixed",
                    "EXIT_ALLOWED", "EXIT", "s_dust", "", "SHORT", -0.00075, 0.00469,
                    True, True, c.utc_now_ms(), "test")

def run_checks():
    orig_mid, orig_mark = c.follower_mid, c.follower_position_mark
    try:
        c.follower_mid = lambda coin: 100.0
        c.follower_position_mark = lambda coin: 100.0

        # The aggregate ledger is 0.00469 while the exchange is 0.00493; the leader owns a short sleeve.
        gw = gateway()
        case_intent = intent()
        ok, status, result = gw._send_real(case_intent)
        gw._append_real_attempt(case_intent, status, result)
        no_invalid = not any(event == "SEND_TERMINAL" and state == "INVALID_WIRE_SIZE"
                             for event, state, _ in gw.test_audit_rows)
        check("MISMATCHED_NONFLAT_DUST_CLOSE_HELD", not ok and status == "PENDING_CLOSE_DEFERRED"
              and abs(gw.pending_close.balance(LEADER, "BTC") - 2.1e-7) < 1e-12 and no_invalid,
              "ok=%s status=%s result=%s balance=%s rows=%s" %
              (ok, status, result, gw.pending_close.balance(LEADER, "BTC"), gw.test_audit_rows))

        # A flat sleeve still falls through to the existing invalid-wire-size terminal.
        gw = gateway(sleeve_size=0.0)
        case_intent = intent()
        ok, status, result = gw._send_real(case_intent)
        gw._append_real_attempt(case_intent, status, result)
        check("FLAT_SLEEVE_KEEPS_INVALID_WIRE_SIZE", not ok and status == "SEND_NOT_ATTEMPTED_INVALID_SIZE"
              and result.get("terminal_state") == "INVALID_WIRE_SIZE"
              and any(event == "SEND_TERMINAL" and state == "INVALID_WIRE_SIZE"
                      for event, state, _ in gw.test_audit_rows)
              and gw.pending_close.balance(LEADER, "BTC") == 0.0,
              "ok=%s status=%s result=%s balance=%s" %
              (ok, status, result, gw.pending_close.balance(LEADER, "BTC")))

        # A transient mismatch still blocks sending held quantity through the strict merge gate.
        gw = gateway()
        gw.pending_close.add(LEADER, "BTC", "BUY", 2.1e-7, c.utc_now_ms())
        before = gw.pending_close.balance(LEADER, "BTC")
        merged, consumed = gw._merge_pending_close(intent(size=0.00001), 0.00001, 5, 90000.0, {})
        check("MISMATCHED_LEDGER_DOES_NOT_MERGE_TO_SEND", merged == 0.00001 and consumed == 0.0
              and gw.pending_close.balance(LEADER, "BTC") == before,
              "merged=%s consumed=%s held=%s" % (merged, consumed, gw.pending_close.balance(LEADER, "BTC")))
    finally:
        c.follower_mid, c.follower_position_mark = orig_mid, orig_mark

if __name__ == "__main__":
    run_checks()
    failed = [name for name, ok in RESULTS if not ok]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
    raise SystemExit(1 if failed else 0)
