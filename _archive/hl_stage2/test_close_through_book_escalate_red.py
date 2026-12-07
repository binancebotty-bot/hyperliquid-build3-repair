"""Close IOC pricing and bounded escalation regression checks."""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="close_escalate_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet-other",
    "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0",
    "HL_LIVE_HOT_SEND_WORKERS": "1", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
    "HL_LIVE_MISSED_ENTRY_RULE": "1", "HL_LIVE_HL_PRIVATE_KEY": "test-stub-key",
    "HL_LIVE_CLOSE_MAX_ATTEMPTS": "3",
})
import HL_Live_Copy_Service_Core as c
c.HLAccount = type("StubAccount", (), {"from_key": staticmethod(lambda key: object())})
c.HLExchange = lambda *a, **k: object()
c.HL_SDK_IMPORT_ERROR = None

R = []
def check(name, ok, detail=""):
    R.append((name, bool(ok)))
    print(("PASS" if ok else "FAIL"), name, detail)
    print("RESULT::%s_%s" % (name, "PASS" if ok else "FAIL"))

LEADER = "0x" + "a" * 40
RESOLVED_BTC = {"ok": True, "sdk_coin": "BTC", "raw_coin": "BTC", "sz_decimals": 3,
                "price_max_decimals": 2, "perp_dexs": [""], "sdk_order_compatible": True,
                "min_order_value_usd": 10.0, "min_size": 0.001, "status": "OK"}

def gateway(adverse=None):
    led = c.ManualLedger(path=tmp / ("ledger_%d.json" % len(R)))
    led.sleeve(LEADER, "BTC")["signed_size"] = 1.0
    led._recompute_net(led.data)
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    gw._resolve_coin = lambda coin: dict(RESOLVED_BTC)
    gw._get_exchange_client = lambda *a, **k: object()
    gw._exchange_client_has_symbol = lambda *a, **k: True
    gw._validate_final_wire_order = lambda *a, **k: (True, {})
    gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
    gw._exchange_client_for_coin = lambda coin: (object(), "BTC")
    gw._pre_send_ownership_gate = lambda intent: (True, {})
    gw._fresh_exchange_net = lambda coin: 1.0
    gw._begin_pending_send = lambda *a, **k: None
    gw._queue_exit_recovery_if_needed = lambda *a, **k: None
    gw.cfg.marketable_bps = lambda: 25.0
    if adverse is not None:
        gw.cfg.max_close_adverse_diff_pct = lambda: adverse
    return gw

def intent(lifecycle="EXIT", side="SELL"):
    fill = c.LeaderFill("f1", LEADER, "BTC", side, 100.0, 1.0, c.utc_now_ms(), "TEST")
    closing = lifecycle in {"EXIT", "REDUCE"}
    return c.Intent("i1", fill, side, 1.0, 100.0, "LIVE", "fixed",
                    "EXIT_ALLOWED" if closing else "ENTRY_ALLOWED", lifecycle,
                    "s1", "", "LONG", 1.0, 1.0, closing, closing, c.utc_now_ms(), "test")

class RejectingExchange:
    def __init__(self, fill_after=None):
        self.prices = []
        self.fill_after = fill_after
    def __call__(self, exchange, coin, is_buy, size, price, tif, reduce_only, *args, **kwargs):
        self.prices.append(price)
        if self.fill_after and len(self.prices) >= self.fill_after:
            return {"status": "ok", "response": {"data": {"statuses": [{"filled": {"oid": "test"}}]}}}
        return {"status": "ok", "response": {"data": {"statuses": [{"error": "could not immediately match"}]}}}

def run_checks():
    orig_mid, orig_mark, orig_network = c.follower_mid, c.follower_position_mark, c.FOLLOWER_NETWORK
    try:
        c.FOLLOWER_NETWORK = "testnet-other"
        c.follower_position_mark = lambda coin: 0.0

        # A 25 bps touch offset is insufficient: the initial close must cross farther through the book.
        c.follower_mid = lambda coin: 100.0
        calls = RejectingExchange(fill_after=1)
        gw = gateway()
        gw._place_order = calls
        gw._send_real(intent())
        check("CLOSE_SELL_PRICES_THROUGH_TOUCH", bool(calls.prices) and calls.prices[0] <= 100.0 * (1 - 0.005),
              "prices=%s" % calls.prices)

        # Each failed IOC reads a new mid and advances the SELL limit at least one tick further.
        mids = iter([100.0, 99.5, 99.0])
        c.follower_mid = lambda coin: next(mids, 99.0)
        calls = RejectingExchange()
        gw = gateway()
        gw._place_order = calls
        gw.audit.append_reconciliation = lambda event, status, **kw: None
        gw._send_real(intent())
        check("CLOSE_RETRIES_REPRICE_FRESH_MID_MONOTONIC", len(calls.prices) == 3 and
              all(a > b for a, b in zip(calls.prices, calls.prices[1:])), "prices=%s" % calls.prices)

        # Exhaustion is bounded and leaves a durable, explicit critical recovery obligation.
        c.follower_mid = lambda coin: 100.0
        calls = RejectingExchange()
        gw = gateway()
        gw._place_order = calls
        recovery_rows = []
        gw.audit.append_reconciliation = lambda event, status, **kw: recovery_rows.append((event, status, kw))
        gw._send_real(intent())
        check("CLOSE_EXHAUSTION_WRITES_CRITICAL_RECOVERY", len(calls.prices) == 3 and any(
            event == "EXIT_RECOVERY" and status == "EXIT_RECOVERY_REQUIRED" and
            row.get("severity") == "CRITICAL" and "severity=CRITICAL" in row.get("notes", "")
            for event, status, row in recovery_rows),
              "attempts=%d rows=%s" % (len(calls.prices), recovery_rows))

        # Adverse-diff tolerance never suppresses a close.
        calls = RejectingExchange(fill_after=1)
        gw = gateway(adverse=0.01)
        gw._place_order = calls
        _ok, status, _result = gw._send_real(intent())
        check("CLOSE_IGNORES_ADVERSE_DIFF_REJECTION", bool(calls.prices) and status != "SEND_NOT_ATTEMPTED_CLOSE_ADVERSE_DIFF",
              "status=%s prices=%s" % (status, calls.prices))

        # Entry retains the configured 20 bps price and fresh-mid source.
        c.follower_mid = lambda coin: 100.0
        calls = RejectingExchange(fill_after=1)
        gw = gateway()
        gw.cfg.marketable_bps = lambda: 20.0
        gw._place_order = calls
        gw._send_real(intent("ENTRY", "BUY"))
        check("ENTRY_20BPS_PRICING_UNCHANGED", bool(calls.prices) and abs(calls.prices[0] - 100.2) < 0.011,
              "prices=%s" % calls.prices)
    finally:
        c.follower_mid, c.follower_position_mark, c.FOLLOWER_NETWORK = orig_mid, orig_mark, orig_network

if __name__ == "__main__":
    run_checks()
    failed = [name for name, ok in R if not ok]
    print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
    raise SystemExit(1 if failed else 0)

def test_recorded_checks_pass():
    run_checks()
    failed = [name for name, ok in R if not ok]
    assert not failed, "failed checks: %s" % failed
