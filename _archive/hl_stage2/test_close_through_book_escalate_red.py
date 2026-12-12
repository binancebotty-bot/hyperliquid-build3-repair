"""Close IOC pricing and bounded escalation regression checks."""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="close_escalate_"))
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
        self.sizes = []
        self.reduce_only = []
        self.fill_after = fill_after
    def __call__(self, exchange, coin, is_buy, size, price, tif, reduce_only, *args, **kwargs):
        self.prices.append(price)
        self.sizes.append(size)
        self.reduce_only.append(reduce_only)
        if self.fill_after and len(self.prices) >= self.fill_after:
            return {"status": "ok", "response": {"data": {"statuses": [{"filled": {"oid": "test"}}]}}}
        return {"status": "ok", "response": {"data": {"statuses": [{"error": "could not immediately match"}]}}}

def run_checks():
    orig_mid, orig_mark, orig_network, orig_leader, orig_now = (
        c.follower_mid, c.follower_position_mark, c.FOLLOWER_NETWORK, c.leader_mid, c.utc_now_ms)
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

        # A fill on retry 2 completes the close and prevents a third IOC send.
        mids = iter([100.0, 99.5])
        c.follower_mid = lambda coin: next(mids, 99.0)
        calls = RejectingExchange(fill_after=2)
        gw = gateway()
        gw._place_order = calls
        gw._send_real(intent())
        check("CLOSE_RETRY_FILL_STOPS_FURTHER_SENDS", len(calls.prices) == 2,
              "prices=%s" % calls.prices)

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

        check("CLOSE_IGNORES_ORDER_NOTIONAL_CAP", c._order_cap_refusal("EXIT", 1.0, 100.0) == "")
        class FailingMarginExchange:
            def update_leverage(self, *args):
                raise RuntimeError("margin mode unavailable")
        gw = gateway()
        check("CLOSE_IGNORES_MARGIN_MODE_FAILURE", gw._ensure_margin_mode(
            FailingMarginExchange(), "BTC", intent(), "EXIT", {}) is None)

        calls = RejectingExchange(fill_after=1)
        gw = gateway()
        gw._place_order = calls
        gw.cfg.send_mode_now = lambda: "CLOSE"
        gw.cfg.master_switch_now = lambda: True
        ok, status = gw.send_if_allowed(intent())
        check("CLOSE_ALLOWED_IN_CLOSE_ONLY_MODE", ok and bool(calls.prices),
              "status=%s prices=%s" % (status, calls.prices))

        # A non-dust below-minimum close is held in the pending-close balance (Boss ruling 12-05), never dropped or sent sub-min.
        calls = RejectingExchange(fill_after=1)
        gw = gateway()
        gw._place_order = calls
        held = []
        gw._pending_close_defer = lambda *a, **k: (held.append(a[-1]) or (False, {"status": "PENDING_CLOSE_HELD"}))
        gw._resolve_coin = lambda coin: dict(RESOLVED_BTC, min_order_value_usd=1000.0)  # notional is below this minimum
        gw._validate_final_wire_order = type(gw)._validate_final_wire_order.__get__(gw, type(gw))  # real min-notional gate
        small_close = intent()
        small_close.copy_size = 0.01
        small_close.copy_notional = 1.0
        _ok, status, _result = gw._send_real(small_close)
        check("CLOSE_BELOW_MIN_HELD_IN_PENDING_BALANCE", held == ["below min notional"] and not calls.prices,
              "status=%s prices=%s held=%s" % (status, calls.prices, held))

        # Closes are not reduce-only, while the size remains capped at this leader's sleeve.
        calls = RejectingExchange(fill_after=1)
        gw = gateway()
        gw.ledger.sleeve(LEADER, "BTC")["signed_size"] = 0.4
        gw._place_order = calls
        gw._send_real(intent())
        check("CLOSE_NOT_REDUCE_ONLY_SLEEVE_CAPPED", bool(calls.prices) and
              all(not ro for ro in calls.reduce_only) and all(size <= 0.4 for size in calls.sizes),
              "reduce_only=%s sizes=%s" % (calls.reduce_only, calls.sizes))

        # Standing-close max age defaults to 300 s (MASTER section 10): a 100 s old close is not cancelled.
        os.environ.pop("HL_LIVE_STANDING_CLOSE_MAX_AGE_SEC", None)
        c.utc_now_ms = lambda: 101000
        default_cancelled = []
        gw = gateway()
        gw._exchange_client_for_coin = lambda coin: (object(), "BTC")
        gw._standing_filled_size = lambda oid, size: 0.0
        gw._owned_fill_size = lambda oid: 0.0
        gw._cancel_order = lambda exchange, coin, oid: (default_cancelled.append(oid) or
            {"response": {"data": {"statuses": ["success"]}}})
        gw._standing_guard_ms = 0
        gw._standing_closes["s1"] = {
            "oid": "young-close", "coin": "BTC", "sdk_coin": "BTC", "size": 1.0, "side": "SELL",
            "intent_id": "young-close-intent", "placed_ms": 1000, "reduce_only": True,
            "sleeve_signed": 1.0, "wallet": LEADER, "led_net": 1.0, "limit_px": 100.0, "sz_dec": 3,
        }
        gw.guard_standing_closes()
        check("STANDING_CLOSE_DEFAULT_AGE_300S", default_cancelled == [], "cancelled=%s" % default_cancelled)

        # Switch OFF: nothing can be re-sent, so the aged reduce-only close is left standing (ruling 12-08).
        os.environ["HL_LIVE_STANDING_CLOSE_MAX_AGE_SEC"] = "1"
        c.utc_now_ms = lambda: 200000
        c.follower_mid = lambda coin: 100.0
        calls = RejectingExchange(fill_after=1)
        gw = gateway()
        gw._place_order = calls
        gw._exchange_client_for_coin = lambda coin: (object(), "BTC")
        off_cancelled = []
        gw._standing_filled_size = lambda oid, size: 0.0
        gw._owned_fill_size = lambda oid: 0.0
        gw._cancel_order = lambda exchange, coin, oid: (off_cancelled.append(oid) or
            {"response": {"data": {"statuses": ["success"]}}})
        gw._standing_guard_ms = 0
        gw.cfg.send_mode_now = lambda: "OFF"
        gw.cfg.master_switch_now = lambda: False
        gw._standing_closes["s1"] = {
            "oid": "old-close", "coin": "BTC", "sdk_coin": "BTC", "size": 1.0, "side": "SELL",
            "intent_id": "old-close-intent", "placed_ms": 1000, "reduce_only": True,
            "sleeve_signed": 1.0, "wallet": LEADER, "led_net": 1.0, "limit_px": 100.0, "sz_dec": 3,
        }
        gw.guard_standing_closes()
        check("AGED_STANDING_CLOSE_SENDS_NOTHING_SWITCH_OFF", off_cancelled == [] and not calls.prices,
              "cancelled=%s prices=%s" % (off_cancelled, calls.prices))

        # Over-close: escalated retries never send more than the first attempt, which is capped at the leader's sleeve.
        big = intent()
        big.copy_size = 5.0
        big.copy_notional = 500.0
        calls = RejectingExchange()
        gw = gateway()
        gw._place_order = calls
        gw.audit.append_reconciliation = lambda event, status, **kw: None
        gw._send_real(big)
        check("CLOSE_RETRIES_NEVER_OVER_CLOSE_SLEEVE", len(calls.sizes) >= 2 and calls.sizes[0] <= 1.0 + 1e-9 and
              all(s <= calls.sizes[0] + 1e-9 for s in calls.sizes),
              "sizes=%s" % calls.sizes)

        # An aged reduce-only standing close is cancelled and retried from a fresh follower mid.
        os.environ["HL_LIVE_STANDING_CLOSE_MAX_AGE_SEC"] = "1"
        c.utc_now_ms = lambda: 200000
        c.follower_mid = lambda coin: 100.0
        calls = RejectingExchange(fill_after=1)
        gw = gateway()
        gw._place_order = calls
        gw._exchange_client_for_coin = lambda coin: (object(), "BTC")
        cancelled = []
        gw._standing_filled_size = lambda oid, size: 0.0
        gw._owned_fill_size = lambda oid: 0.0
        gw._cancel_order = lambda exchange, coin, oid: (cancelled.append(oid) or
            {"response": {"data": {"statuses": ["success"]}}})
        gw._standing_guard_ms = 0
        gw.cfg.send_mode_now = lambda: "CLOSE"  # switch ON for this check: the re-price is gated on it
        gw.cfg.master_switch_now = lambda: True
        gw._standing_closes["s1"] = {
            "oid": "old-close", "coin": "BTC", "sdk_coin": "BTC", "size": 1.0, "side": "SELL",
            "intent_id": "old-close-intent", "placed_ms": 1000, "reduce_only": True,
            "sleeve_signed": 1.0, "wallet": LEADER, "led_net": 1.0, "limit_px": 100.0, "sz_dec": 3,
        }
        gw.guard_standing_closes()
        check("AGED_STANDING_CLOSE_CANCELS_AND_REPRICES", cancelled == ["old-close"] and
              bool(calls.prices) and calls.prices[0] < 100.0,
              "cancelled=%s prices=%s" % (cancelled, calls.prices))

        # Close limit vs follower mid is ALERTED (audit row) but never blocks the close.
        os.environ["HL_LIVE_CLOSE_DIFF_ALERT_BPS"] = "10"
        c.follower_mid = lambda coin: 100.0
        calls = RejectingExchange(fill_after=1)
        gw = gateway()
        gw._place_order = calls
        diff_rows = []
        gw.audit.append_reconciliation = lambda event, status, **kw: diff_rows.append((event, status, kw))
        gw._send_real(intent())
        os.environ.pop("HL_LIVE_CLOSE_DIFF_ALERT_BPS", None)
        check("CLOSE_DIFF_VS_MID_LOGGED_NOT_BLOCKED", bool(calls.prices) and any(
            "diff_vs_mid" in str(kw.get("notes", "")) for _e, _s, kw in diff_rows),
              "prices=%s rows=%s" % (calls.prices, [kw.get("notes") for _e, _s, kw in diff_rows]))

        # Alert threshold: the UI percent wins (0.2% = 20 bps); unset or 0 falls back to HL_LIVE_CLOSE_DIFF_ALERT_BPS (default 100).
        os.environ.pop("HL_LIVE_CLOSE_DIFF_ALERT_BPS", None)
        conv_ok = abs(c.close_diff_alert_bps(0.2) - 20.0) < 1e-9 and abs(c.close_diff_alert_bps(0.0) - 100.0) < 1e-9
        os.environ["HL_LIVE_CLOSE_DIFF_ALERT_BPS"] = "35"
        fallback_ok = abs(c.close_diff_alert_bps(0.0) - 35.0) < 1e-9 and abs(c.close_diff_alert_bps(0.2) - 20.0) < 1e-9
        os.environ.pop("HL_LIVE_CLOSE_DIFF_ALERT_BPS", None)
        check("CLOSE_DIFF_ALERT_BPS_CONVERSION_AND_FALLBACK", conv_ok and fallback_ok,
              "conv=%s fallback=%s" % (conv_ok, fallback_ok))

        # A UI threshold of 0.01% (1 bps) alerts on a close 50 bps from mid but never blocks it.
        calls = RejectingExchange(fill_after=1)
        gw = gateway(adverse=0.01)
        gw._place_order = calls
        ui_rows = []
        gw.audit.append_reconciliation = lambda event, status, **kw: ui_rows.append((event, status, kw))
        gw._send_real(intent())
        check("CLOSE_DIFF_ALERT_FROM_UI_PCT_NEVER_BLOCKS", bool(calls.prices) and any(
            "diff_vs_mid" in str(kw.get("notes", "")) for _e, _s, kw in ui_rows),
              "prices=%s rows=%s" % (calls.prices, [kw.get("notes") for _e, _s, kw in ui_rows]))

        # Entry retains the configured 20 bps price and fresh-mid source.
        c.follower_mid = lambda coin: 100.0
        calls = RejectingExchange(fill_after=1)
        gw = gateway()
        gw.cfg.marketable_bps = lambda: 20.0
        gw._place_order = calls
        c.leader_mid = lambda coin, use_cached=False: 100.0
        original_snapshot = c.follower_mid_snapshot
        try:
            acquired_ms = c.utc_now_ms()
            c.follower_mid_snapshot = lambda coin: (100.0, (acquired_ms, acquired_ms + 5000))
            gw._send_real(intent("ENTRY", "BUY"))
        finally:
            c.follower_mid_snapshot = original_snapshot
        check("ENTRY_20BPS_PRICING_UNCHANGED", bool(calls.prices) and abs(calls.prices[0] - 100.2) < 0.011,
              "prices=%s" % calls.prices)
    finally:
        c.follower_mid, c.follower_position_mark, c.FOLLOWER_NETWORK, c.leader_mid, c.utc_now_ms = (
            orig_mid, orig_mark, orig_network, orig_leader, orig_now)

if __name__ == "__main__":
    run_checks()
    failed = [name for name, ok in R if not ok]
    print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
    raise SystemExit(1 if failed else 0)

def test_recorded_checks_pass():
    run_checks()
    failed = [name for name, ok in R if not ok]
    assert not failed, "failed checks: %s" % failed
