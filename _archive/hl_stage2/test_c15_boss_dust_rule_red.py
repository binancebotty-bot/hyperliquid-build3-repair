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

        # Boss dust rule (Gate B): a reduce-only close of an owned sleeve that closes the account's WHOLE position in the
        # coin under the exchange minimum must be attempted, not held as dust. Whole position = 0.00049 BTC at $100 = $0.049.
        whole = 0.00049
        gw = gateway(sleeve_size=-whole)
        gw.audit.append_reconciliation = lambda event, status, **kw: gw.test_audit_rows.append((event, status, kw))
        gw._fresh_exchange_net = lambda coin: whole
        gw._persisted_exchange_positions = lambda: ({"BTC": whole}, "")
        whole_intent = intent(size=whole)
        ok, status, result = gw._send_real(whole_intent)
        gw._append_real_attempt(whole_intent, status, result)
        terminal = (result or {}).get("terminal_state", "")
        check("C15_WHOLE_POSITION_DUST_CLOSE_IS_ATTEMPTED",
              terminal not in {"DUST_BELOW_MIN_NOTIONAL", "INVALID_WIRE_SIZE", "PENDING_CLOSE_DEFERRED"}
              and (result or {}).get("wire_size", 0) > 0,
              "ok=%s status=%s terminal=%s result=%s" % (ok, status, terminal, result))

        # Boss dust rule, other half: a SLIVER that leaves the account non-flat stays blocked as dust, not sent.
        gw = gateway(sleeve_size=-0.00075)
        gw.audit.append_reconciliation = lambda event, status, **kw: gw.test_audit_rows.append((event, status, kw))
        sliver = intent(size=2.1e-7)
        ok, status, result = gw._send_real(sliver)
        gw._append_real_attempt(sliver, status, result)
        check("C15_NONFLAT_SLIVER_STAYS_BLOCKED", not ok and (result or {}).get("exchange_called") is False,
              "ok=%s status=%s result=%s" % (ok, status, result))
    finally:
        c.follower_mid, c.follower_position_mark = orig_mid, orig_mark

if __name__ == "__main__":
    run_checks()
    failed = [name for name, ok in RESULTS if not ok]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
    raise SystemExit(1 if failed else 0)
