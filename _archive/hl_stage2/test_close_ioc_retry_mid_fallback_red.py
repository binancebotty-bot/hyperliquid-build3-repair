"""Close IOC retry pricing falls back to the follower position mark."""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="close_ioc_mid_fallback_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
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

def gateway():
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
    gw.cfg.marketable_bps = lambda: 25.0
    return gw

def intent():
    fill = c.LeaderFill("f1", LEADER, "BTC", "SELL", 100.0, 1.0, c.utc_now_ms(), "TEST")
    return c.Intent("i1", fill, "SELL", 1.0, 100.0, "LIVE", "fixed",
                    "EXIT_ALLOWED", "EXIT", "s1", "", "LONG", 1.0, 1.0, True, True,
                    c.utc_now_ms(), "test")

class RejectingExchange:
    def __init__(self, fill_after=None):
        self.prices, self.tifs, self.sizes = [], [], []
        self.fill_after = fill_after
    def __call__(self, exchange, coin, is_buy, size, price, tif, reduce_only, *args, **kwargs):
        self.prices.append(price)
        self.tifs.append(tif)
        self.sizes.append(size)
        if tif == "Gtc":
            return {"status": "ok", "response": {"data": {"statuses": [{"resting": {"oid": "rest"}}]}}}
        if self.fill_after and len([x for x in self.tifs if x == "Ioc"]) >= self.fill_after:
            return {"status": "ok", "response": {"data": {"statuses": [{"filled": {"oid": "test"}}]}}}
        return {"status": "ok", "response": {"data": {"statuses": [{"error": "could not immediately match"}]}}}

def use_real_resting_fallback(gw):
    gw.cfg.master_switch_now = lambda: True
    gw._queue_exit_recovery_if_needed = lambda *a, **k: c.SenderGateway._queue_exit_recovery_if_needed(gw, *a, **k)

def run_checks():
    orig_mid, orig_mark, orig_network = c.follower_mid, c.follower_position_mark, c.FOLLOWER_NETWORK
    try:
        c.FOLLOWER_NETWORK = "testnet-other"
        c.follower_mid = lambda coin: 100.0
        c.follower_position_mark = lambda coin: 0.0

        # When retry mids disappear, the follower position mark still prices a crossing IOC.
        mids = iter([100.0, 0.0])
        c.follower_mid = lambda coin: next(mids, 0.0)
        c.follower_position_mark = lambda coin: 100.0
        calls = RejectingExchange(fill_after=2)
        gw = gateway()
        gw._place_order = calls
        gw.audit.append_reconciliation = lambda event, status, **kw: None
        gw._send_real(intent())
        ioc = [p for p, tif in zip(calls.prices, calls.tifs) if tif == "Ioc"]
        check("RETRY_MARK_FALLBACK_CROSSES_FIRST_LIMIT", len(ioc) == 2 and ioc[1] < ioc[0]
              and ioc[1] >= 100.0 * (1 - 300.0 / 10000.0),
              "ioc_prices=%s tifs=%s" % (ioc, calls.tifs))

        # With both price sources unavailable, the retry ends, records CRITICAL, then rests the close.
        c.follower_mid = lambda coin: 0.0
        c.follower_position_mark = lambda coin: 0.0
        calls = RejectingExchange()
        gw = gateway()
        gw._place_order = calls
        recovery_rows = []
        gw.audit.append_reconciliation = lambda event, status, **kw: recovery_rows.append((event, status, kw))
        use_real_resting_fallback(gw)
        gw._send_real(intent())
        ioc_count = calls.tifs.count("Ioc")
        critical = any(event == "EXIT_RECOVERY" and status == "EXIT_RECOVERY_REQUIRED"
                       and row.get("severity") == "CRITICAL"
                       and "close remains owed" in row.get("notes", "")
                       for event, status, row in recovery_rows)
        check("MISSING_ALL_MIDS_BOUNDED_CRITICAL_THEN_REST", ioc_count <= 3 and critical
              and calls.tifs[-1:] == ["Gtc"] and calls.tifs.index("Gtc") == len(calls.tifs) - 1,
              "tifs=%s rows=%s" % (calls.tifs, recovery_rows))

        # A live mid still drives monotonic offset escalation through the configured attempt cap.
        c.follower_mid = lambda coin: 100.0
        c.follower_position_mark = lambda coin: 0.0
        calls = RejectingExchange()
        gw = gateway()
        gw._place_order = calls
        gw.audit.append_reconciliation = lambda event, status, **kw: None
        cap_intent = intent()
        cap_intent.sleeve_id = "s_mid_attempt_cap"
        gw._send_real(cap_intent)
        ioc = [p for p, tif in zip(calls.prices, calls.tifs) if tif == "Ioc"]
        check("MID_RETRIES_ESCALATE_TO_ATTEMPT_CAP", len(ioc) == 3
              and all(a > b for a, b in zip(ioc, ioc[1:]))
              and ioc[-1] >= 100.0 * (1 - 300.0 / 10000.0),
              "ioc_prices=%s tifs=%s" % (ioc, calls.tifs))
    finally:
        c.follower_mid, c.follower_position_mark, c.FOLLOWER_NETWORK = orig_mid, orig_mark, orig_network

if __name__ == "__main__":
    run_checks()
    failed = [name for name, ok in R if not ok]
    print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
    raise SystemExit(1 if failed else 0)
