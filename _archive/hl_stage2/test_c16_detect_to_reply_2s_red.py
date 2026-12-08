"""C16 sender-level (red-first): leader fill detected to exchange reply within 2000 ms, real timestamps; a slow exchange is reported, not hidden."""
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

import time as _time

class _Exchange:
    def __init__(self, delay_s=0.0):
        self.delay_s = delay_s
        self.calls = 0
    def order(self, *args, **kwargs):
        self.calls += 1
        if self.delay_s:
            _time.sleep(self.delay_s)
        return {"status": "ok", "response": {"data": {"statuses": [{"filled": {"oid": 731}}]}}}

def detect_intent(size=0.001):
    # Detection time is the engine's own receive stamp (ws_received_ms), taken now with the real clock.
    fill = c.LeaderFill("c16-fill", LEADER, "BTC", "SELL", 100.0, size,
                        c.utc_now_ms(), "WS_CAPTURED", ws_received_ms=c.utc_now_ms())
    return c.Intent("c16-intent", fill, "SELL", size, 100.0 * size, "LIVE", "fixed",
                    "EXIT_ALLOWED", "EXIT", "s_c16", "", "SHORT", -size, size,
                    True, True, c.utc_now_ms(), "test")

def _run(delay_s):
    gw = gateway(sleeve_size=-0.001)
    gw.audit.append_reconciliation = lambda event, status, **kw: gw.test_audit_rows.append((event, status, kw))
    gw._fresh_exchange_net = lambda coin: 0.001
    gw._persisted_exchange_positions = lambda: ({"BTC": 0.001}, "")
    gw.cfg.send_mode_now = lambda: "ON"  # real sends enabled for this test (default OFF blocks before exchange.order)
    ex = _Exchange(delay_s)
    gw._get_exchange_client = lambda *a, **k: ex
    gw._exchange_client_for_coin = lambda coin: (ex, "BTC")
    it = detect_intent()
    ok, status, result = gw._send_real(it)
    gw._append_real_attempt(it, status, result)
    timing = (result or {}).get("timing", {})
    detected = it.fill.ws_received_ms
    finished = int(timing.get("exchange_call_finished_ms") or 0)
    elapsed = finished - detected if finished and detected else None
    return ex, result, elapsed

def run_checks():
    orig_mid, orig_mark = c.follower_mid, c.follower_position_mark
    try:
        c.follower_mid = lambda coin: 100.0
        c.follower_position_mark = lambda coin: 100.0

        # Fast exchange: reply must be recorded within 2000 ms of detection.
        ex, result, elapsed = _run(0.0)
        recorded = (result or {}).get("exchange_response") or {}
        check("C16A_FAST_EXCHANGE_REPLY_WITHIN_2S",
              ex.calls == 1 and elapsed is not None and 0 <= elapsed <= 2000 and bool(recorded),
              "calls=%s elapsed_ms=%s recorded=%s status=%s" % (ex.calls, elapsed, bool(recorded), (result or {}).get("terminal_state")))

        # Slow exchange (2.5 s): the true elapsed time must be reported, not hidden, and the reply still recorded.
        ex, result, elapsed = _run(2.5)
        recorded = (result or {}).get("exchange_response") or {}
        check("C16B_SLOW_EXCHANGE_IS_REPORTED_NOT_HIDDEN",
              ex.calls == 1 and elapsed is not None and elapsed > 2000 and bool(recorded),
              "calls=%s elapsed_ms=%s recorded=%s" % (ex.calls, elapsed, bool(recorded)))
    finally:
        c.follower_mid, c.follower_position_mark = orig_mid, orig_mark

if __name__ == "__main__":
    run_checks()
    failed = [name for name, ok in RESULTS if not ok]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
    raise SystemExit(1 if failed else 0)
