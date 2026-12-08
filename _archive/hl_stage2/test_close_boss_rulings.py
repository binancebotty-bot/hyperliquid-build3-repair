"""Boss rulings, 30 Nov 12:38Z (coordinator note):
(2) a close MAY cross zero: no clamp to the readable net; the owned size goes out, not reduce-only.
(4) a ledger/exchange mismatch only alerts and logs; the close still sends the owned size, not reduce-only;
    no owed queue is written by closes any more.
Run from _archive/hl_stage2: python -u test_close_boss_rulings.py   (also runs under pytest)"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="bossrul_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0", "HL_LIVE_PREWARM_SYMBOL_META": "0",
    "HL_LIVE_PREWARM_SDK_CLIENT": "0", "HL_LIVE_HOT_SEND_WORKERS": "1", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
    "HL_LIVE_MISSED_ENTRY_RULE": "1", "HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64,
})
import HL_Live_Copy_Service_Core as c

R = []
def check(n, ok, d=""):
    R.append((n, bool(ok))); print(("PASS" if ok else "FAIL"), n, d); print("RESULT::%s_%s" % (n, "PASS" if ok else "FAIL"))

LEADER = "0x" + "a" * 40
OTHER = "0x" + "b" * 40
CALLS = []
ALERTS = []
c.HLAccount = type("StubAccount", (), {"from_key": staticmethod(lambda k: object())})
c.HLExchange = lambda *a, **k: object()
c.HL_SDK_IMPORT_ERROR = None

RESOLVED_BTC = {"ok": True, "sdk_coin": "BTC", "raw_coin": "BTC", "sz_decimals": 3, "price_max_decimals": 2,
                "perp_dexs": [""], "sdk_order_compatible": True, "min_order_value_usd": 10.0, "min_size": 0.001, "status": "OK"}

def record_order(exchange, sdk_coin, is_buy, size, limit_px, tif, reduce_only, *args, **kwargs):
    CALLS.append({"size": size, "reduce_only": bool(reduce_only)})
    return {"status": "ok", "response": {"data": {"statuses": [{"filled": {"oid": "rulings-test"}}]}}}

def gateway(led_size, ex_net, other_size=0.0):
    led = c.ManualLedger(path=tmp / ("l%d.json" % len(CALLS) + str(len(R))))
    led.sleeve(LEADER, "BTC")["signed_size"] = led_size
    if other_size:
        led.sleeve(OTHER, "BTC")["signed_size"] = other_size
    led._recompute_net(led.data)
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    gw._resolve_coin = lambda coin: dict(RESOLVED_BTC)
    gw._get_exchange_client = lambda *a, **k: object()
    gw._exchange_client_has_symbol = lambda *a, **k: True
    gw._validate_final_wire_order = lambda *a, **k: (True, {})
    gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
    gw._exchange_client_for_coin = lambda raw_coin: (object(), "BTC")
    gw._pre_send_ownership_gate = lambda intent: (True, {})
    gw._fresh_exchange_net = lambda coin: ex_net
    gw._place_order = record_order
    gw.leader_reduced_since = lambda f: 0
    return gw

def intent(lifecycle, side, size):
    fill = c.LeaderFill("f1", LEADER, "BTC", side, 100.0, size, c.utc_now_ms(), "TEST")
    closing = lifecycle in {"EXIT", "REDUCE"}
    return c.Intent("i1", fill, side, size, size * 100.0, "LIVE", "fixed",
                    "EXIT_ALLOWED" if closing else "ENTRY_ALLOWED", lifecycle,
                    "s1", "", "LONG", size, size, closing, closing, c.utc_now_ms(), f"lifecycle={lifecycle};")

def run_checks():
    R.clear(); CALLS.clear(); ALERTS.clear()
    orig_alert, orig_fresh = c.log_error, None
    c.log_error = lambda name, exc=None, *a, **k: ALERTS.append(name)
    try:
        # CR_RO_01: exchange netting alone never selects reduce-only.
        gw = gateway(led_size=1.0, ex_net=1.0)
        check("CR_RO_01_NETTING_DOES_NOT_SET_REDUCE_ONLY",
              c.SenderGateway._reduce_only_on_wire(intent("EXIT", "SELL", 1.0), 1.0) is False)
        check("EXCHANGE_REQUIRED_CLOSE_RETRY_MAY_USE_REDUCE_ONLY",
              c.SenderGateway._reduce_only_on_wire(intent("EXIT", "SELL", 1.0), 1.0, True) is True)

        # CR_RO_03: local sizing conditions do not set reduce-only; missing ownership blocks the send.
        gw = gateway(led_size=1.0, ex_net=1.0)
        close = intent("EXIT", "SELL", 1.0)
        check("CR_RO_03_NO_SIZE_DECIMALS_NOT_REDUCE_ONLY",
              gw._close_wire_plan(close, 1.0, None) == (False, 1.0, ""))
        check("CR_RO_03_DUST_NOT_REDUCE_ONLY",
              gw._close_wire_plan(close, 1.0, 3, timing={"dust_close_below_min_notional": "1<10"})
              == (False, 1.0, ""))
        os.environ["HL_LIVE_CLOSE_TO_TARGET"] = "0"
        try:
            check("CR_RO_03_CLOSE_TO_TARGET_OFF_NOT_REDUCE_ONLY",
                  gw._close_wire_plan(close, 1.0, 3) == (False, 1.0, ""))
        finally:
            os.environ.pop("HL_LIVE_CLOSE_TO_TARGET", None)
        no_ledger = gateway(led_size=1.0, ex_net=1.0)
        no_ledger.ledger = None
        no_ledger_result = no_ledger._close_wire_plan(close, 1.0, 3)
        check("CR_RO_03_NO_LEDGER_SENDS_NOTHING_AND_ALERTS",
              no_ledger_result == (False, 0.0, "no ownership record; close not sent")
              and "close_no_ownership_record" in ALERTS)
        ALERTS.clear()
        no_owned_fill = gateway(led_size=0.0, ex_net=1.0)
        no_owned_result = no_owned_fill._close_wire_plan(close, 1.0, 3)
        check("NO_OWNERSHIP_RECORD_SENDS_NOTHING_AND_ALERTS",
              no_owned_result == (False, 0.0, "no ownership record; close not sent")
              and "close_no_ownership_record" in ALERTS)

        # Unreadable net is re-read once, then the owned size is still sent without reduce-only.
        unreadable = gateway(led_size=1.0, ex_net=1.0)
        reads = []
        unreadable._fresh_exchange_net = lambda coin: (reads.append(coin), None)[1]
        plan = unreadable._close_wire_plan(close, 1.0, 3)
        check("UNREADABLE_NET_REREAD_ONCE_SENDS_OWNED_SIZE_NOT_REDUCE_ONLY",
              plan == (False, 1.0, "") and len(reads) == 2, f"plan={plan} reads={reads}")

        # (2) close crosses zero with another sleeve on the coin (line 18 does not apply): long 1.0 for us, short 0.5 for
        # the other leader, so the ledger net 0.5 agrees with the exchange 0.5. We sell 1.0: the owned size goes out, not
        # reduce-only, and the net flips to short 0.5 as the ledger expects.
        CALLS.clear(); ALERTS.clear()
        gw = gateway(led_size=1.0, ex_net=0.5, other_size=-0.5)
        ok, status, res = gw._send_real(intent("EXIT", "SELL", 1.0))
        check("CROSS_ZERO_CLOSE_SENDS_OWNED_SIZE", len(CALLS) == 1 and abs(CALLS[0]["size"] - 1.0) < 1e-9,
              f"status={status} calls={CALLS}")
        check("CROSS_ZERO_CLOSE_IS_NOT_REDUCE_ONLY", len(CALLS) == 1 and CALLS[0]["reduce_only"] is False, f"calls={CALLS}")
        check("CROSS_ZERO_CLOSE_WRITES_NO_OWED", gw.owed.get(LEADER, "BTC") is None, str(gw.owed.get(LEADER, "BTC")))

        # Boss 30 Nov 12:50Z (final, line 9): sole sleeve too. Leader sells 1.0, readable net 0.4: the owned 1.0 goes out, not
        # reduce-only, not clamped to the net; the account follows the sleeve, even past flat.
        CALLS.clear(); ALERTS.clear()
        gw = gateway(led_size=1.0, ex_net=0.4)
        ok, status, res = gw._send_real(intent("EXIT", "SELL", 1.0))
        check("SOLE_SLEEVE_CLOSE_SENDS_OWNED_SIZE_NOT_CLAMPED", len(CALLS) == 1 and abs(CALLS[0]["size"] - 1.0) < 1e-9
              and CALLS[0]["reduce_only"] is False, f"status={status} calls={CALLS}")
        check("SOLE_SLEEVE_CLOSE_WRITES_NO_OWED", gw.owed.get(LEADER, "BTC") is None, str(gw.owed.get(LEADER, "BTC")))

        # (4) ledger 1.5 (two leaders) vs exchange 0.6: mismatch. The owned size still goes out, not reduce-only, and alerts.
        CALLS.clear(); ALERTS.clear()
        gw = gateway(led_size=1.0, ex_net=0.6, other_size=0.5)
        ok, status, res = gw._send_real(intent("EXIT", "SELL", 1.0))
        check("MISMATCH_CLOSE_SENDS_OWNED_SIZE_NOT_REDUCE_ONLY", len(CALLS) == 1 and abs(CALLS[0]["size"] - 1.0) < 1e-9
              and CALLS[0]["reduce_only"] is False, f"status={status} calls={CALLS}")
        check("MISMATCH_CLOSE_ALERTS", "close_ledger_exchange_mismatch" in ALERTS, f"alerts={ALERTS}")
        check("MISMATCH_CLOSE_WRITES_NO_OWED", gw.owed.get(LEADER, "BTC") is None, str(gw.owed.get(LEADER, "BTC")))
    finally:
        c.log_error = orig_alert

failed = []
def test_boss_rulings_on_close_cross_zero_and_mismatch():
    run_checks()
    bad = [n for n, ok in R if not ok]
    assert bad == [], "failed checks: %s" % bad

if __name__ == "__main__":
    run_checks()
    failed = [n for n, ok in R if not ok]
    print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
    raise SystemExit(1 if failed else 0)
