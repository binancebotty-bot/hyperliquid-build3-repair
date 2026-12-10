"""Red-first close-tolerance coverage (testnet harness only).

The fixture intentionally follows test_close_missing_follower_mid.gateway()/intent().
It stubs _pre_exchange_asset_safety, _pre_send_ownership_gate, and
_validate_final_wire_order permissively, and replaces _place_order with a recorder.
Those gates are therefore NOT under test here. Tolerance behavior is exercised
through send_if_allowed/_send_real, including the real close pricing/recovery path.
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
_TMP = Path(tempfile.mkdtemp(prefix="close_tolerance_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(_TMP / "audit"),
    "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LIVE_WS_ENABLED": "0",
    "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_PREWARM_SYMBOL_META": "0",
    "HL_LIVE_PREWARM_SDK_CLIENT": "0",
    "HL_LIVE_HOT_SEND_WORKERS": "1",
    "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
    "HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64,
    "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet",
})
import sys as _iso_sys, os as _iso_os
_iso_sys.path.insert(0, _iso_os.path.dirname(_iso_os.path.abspath(__file__)))
import _test_isolation  # noqa: F401  (test data and network isolation)
import HL_Live_Copy_Service_Core as c

LEADER = "0x" + "a" * 40
CALLS = []
_LEDGER_SEQ = 0
ENTRY_PX = 100.0
FOLLOWER_MID = 90.0

class FakeExchange:
    def order(self, coin, is_buy, size, px, tif, reduce_only=False):
        CALLS.append(dict(coin=coin, is_buy=is_buy, size=size, px=px, tif=tif, reduce_only=reduce_only))
        # A marketable attempt fills; a recovery GTC is recorded by this seam too.
        if str(tif).lower() == "gtc":
            return {"status": "ok", "response": {"data": {"statuses": [{"resting": {"oid": "1001"}}]}}}
        return {"status": "ok", "response": {"data": {"statuses": [{"filled": {"oid": "close-1"}}]}}}

    def cancel(self, coin, oid):
        return {"status": "ok", "response": {"data": {"statuses": ["success"]}}}

RESOLVED_BTC = {"ok": True, "sdk_coin": "BTC", "raw_coin": "BTC", "sz_decimals": 3,
                "price_max_decimals": 2, "perp_dexs": [""], "sdk_order_compatible": True,
                "min_order_value_usd": 10.0, "min_size": 0.001, "status": "OK"}

def configure(tolerance_pct):
    c.atomic_write_json(c.LIVE_CONFIG_FILE, {
        "auto_send_enabled": True,
        "global_controls": {"send_mode": "ON", "marketable_bps": 5,
                            "max_close_adverse_diff_pct": tolerance_pct,
                            "min_notional": 1, "max_order_notional_usd": 100000},
        "wallets": {LEADER: {"enabled": True, "mode": "ON", "copy_mode": "fixed",
                             "fixed_notional": 1000, "enabled_at_ms": c.utc_now_ms() - 10000}},
    })

def gateway(tolerance_pct=1.0, held=1.0, entry=ENTRY_PX):
    configure(tolerance_pct)
    global _LEDGER_SEQ
    _LEDGER_SEQ += 1
    led = c.ManualLedger(path=_TMP / ("ledger-%d.json" % _LEDGER_SEQ))
    sleeve = led.sleeve(LEADER, "BTC")
    sleeve["signed_size"] = held
    # Explicit entry basis enables the profitable-close case.
    sleeve["avg_entry_px"] = entry
    led._recompute_net(led.data)
    c.atomic_write_json(c.STANDING_CLOSES_FILE, {})
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    assert gw._standing_closes == {}
    fake = FakeExchange()
    gw._resolve_coin = lambda coin: dict(RESOLVED_BTC)
    gw._get_exchange_client = lambda *a, **k: fake
    gw._exchange_client_has_symbol = lambda *a, **k: True
    gw._validate_final_wire_order = lambda *a, **k: (True, {})
    gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
    gw._exchange_client_for_coin = lambda raw_coin: (fake, "BTC")
    gw._pre_send_ownership_gate = lambda intent: (True, {})
    gw._fresh_exchange_net = lambda coin: held
    gw._place_order = lambda exchange, sdk_coin, is_buy, size, limit_px, tif, reduce_only, *a, **k: (
        CALLS.append(dict(coin=sdk_coin, is_buy=is_buy, size=size, px=limit_px, tif=tif,
                          reduce_only=bool(reduce_only))) or
        ({"status": "ok", "response": {"data": {"statuses": [
            {"resting": {"oid": "1001"}} if str(tif).lower() == "gtc"
            else {"filled": {"oid": "close-1"}}]}}})
    )
    gw.leader_reduced_since = lambda fill: 0
    return gw

def intent(size=1.0):
    fill = c.LeaderFill("f-tol", LEADER, "BTC", "SELL", ENTRY_PX, size,
                        c.utc_now_ms(), "TEST")
    return c.Intent("i-tol", fill, "SELL", size, size * ENTRY_PX, "LIVE", "fixed",
                    "EXIT_ALLOWED", "EXIT", "s-tol", "", "LONG", size, size,
                    True, True, c.utc_now_ms(), "lifecycle=EXIT;")

def send(mid, tolerance=1.0, held=1.0, entry=ENTRY_PX):
    global FOLLOWER_MID
    FOLLOWER_MID = mid
    old = c.follower_mid
    c.follower_mid = lambda coin: FOLLOWER_MID
    try:
        CALLS.clear()
        gw = gateway(tolerance, held, entry)
        result = gw.send_if_allowed(intent())
        return gw, result
    finally:
        c.follower_mid = old

def test_close_within_tolerance_sends_marketable():
    gw, (ok, status) = send(99.5, tolerance=1.0)
    assert ok and len(CALLS) == 1 and CALLS[0]["tif"] != "Gtc", (status, CALLS)

def test_close_outside_tolerance_but_profitable_sends_marketable():
    # Mid 90 is outside tolerance vs leader 100, but profitable over entry 80.
    gw, (ok, status) = send(90.0, tolerance=1.0, entry=80.0)
    assert ok and len(CALLS) == 1 and CALLS[0]["tif"] != "Gtc", (status, CALLS)

def test_underwater_close_outside_tolerance_rests_and_reconciles():
    gw, (ok, status) = send(90.0, tolerance=1.0, entry=100.0)
    assert not ok and len(CALLS) == 1, (status, CALLS)
    assert CALLS[0]["tif"].lower() == "gtc" and CALLS[0]["px"] == 100.0, (status, CALLS)
    assert gw._standing_closes, "expected standing close registry _standing_closes"
    # AuditLogWriter stores reconciliation via its configured audit path; status is the fallback assertion.
    assert "TOLERANCE" in status.upper() or "RECOVERY" in status.upper(), status

def test_duplicate_rest_is_not_placed_twice():
    gw = gateway(tolerance_pct=1.0, held=2.0, entry=100.0)
    old = c.follower_mid
    c.follower_mid = lambda coin: 90.0
    CALLS.clear()
    try:
        first_ok, first_status = gw.send_if_allowed(intent())
        assert not first_ok and len(CALLS) == 1, (first_status, CALLS)
        assert CALLS[0]["tif"].lower() == "gtc" and CALLS[0]["px"] == 100.0, (first_status, CALLS)
        assert gw._standing_closes.get("s-tol"), gw._standing_closes
        original_oid = gw._standing_closes["s-tol"]["oid"]
        assert original_oid == "1001", gw._standing_closes
        # Keep the real rest live when the second close tries to withdraw it.
        exchange, _ = gw._exchange_client_for_coin("BTC")
        exchange.cancel = lambda coin, oid: {"status": "error", "response": {"data": {"statuses": [{"error": "cancel unavailable"}]}}}

        audit_path = c.RECONCILIATION_CSV
        before = len(c.read_csv_rows(audit_path))
        calls_before = len(CALLS)
        second_ok, second_reason = gw.send_if_allowed(intent(size=1.5))
        assert len(CALLS) == calls_before, (second_reason, CALLS)
        assert second_ok is False and second_reason == "TOLERANCE_REST_ALREADY_ACTIVE", (second_ok, second_reason)
        rows = c.read_csv_rows(audit_path)[before:]
        duplicate_rows = [row for row in rows if row.get("event") == "CLOSE_TOLERANCE"
                          and row.get("status") == "CLOSE_OUTSIDE_TOLERANCE_DUPLICATE_REST"]
        assert len(duplicate_rows) == 1, rows
        sleeve_rows = [row for sleeve, row in gw._standing_closes.items() if sleeve == "s-tol"]
        assert len(sleeve_rows) == 1 and sleeve_rows[0].get("oid") == original_oid, gw._standing_closes
    finally:
        c.follower_mid = old

def _seed_standing_close(gw, *, placed_ms=None):
    gw._standing_closes["s-tol"] = {
        "oid": "1001", "sdk_coin": "BTC", "side": "SELL", "size": 1.0,
        "placed_ms": c.utc_now_ms() if placed_ms is None else placed_ms,
        "wallet": LEADER, "coin": "BTC", "intent_id": "i-tol",
    }

def test_standing_close_resolves_on_leader_close_partial_fill_is_owed(monkeypatch):
    gw = gateway(held=1.0)
    fake = FakeExchange()
    calls = []
    cancel = fake.cancel
    fake.cancel = lambda coin, oid: (calls.append((coin, oid)) or cancel(coin, oid))
    _seed_standing_close(gw)

    original_post_many = c._XNET.post_many
    try:
        c._XNET.post_many = lambda *args, **kwargs: [{
            "ok": True, "data": {"order": {"order": {"origSz": "1.0", "sz": "1.0"}}}
        }]
        wire_size, result = gw._withdraw_standing_close(fake, intent(), 1.0, 3, {})
    finally:
        c._XNET.post_many = original_post_many
    assert calls == [("BTC", 1001)]
    assert "s-tol" not in gw._standing_closes
    assert result is None
    assert wire_size == 1.0

    _seed_standing_close(gw)
    original_post_many = c._XNET.post_many
    try:
        c._XNET.post_many = lambda *args, **kwargs: [{
            "ok": True, "data": {"order": {"order": {"origSz": "1.0", "sz": "0.6"}}}
        }]
        wire_size, result = gw._withdraw_standing_close(fake, intent(), 1.0, 3, {})
    finally:
        c._XNET.post_many = original_post_many
    assert result is None
    assert wire_size == 0.6
    assert "s-tol" not in gw._standing_closes

def test_stale_standing_close_escalates_once_and_remains_reserved(monkeypatch):
    monkeypatch.setenv("HL_LIVE_CLOSE_FAULT_SEC", "120")
    gw = gateway(held=1.0)
    _seed_standing_close(gw, placed_ms=c.utc_now_ms() - 200_000)
    audit_path = c.RECONCILIATION_CSV
    before = len(c.read_csv_rows(audit_path))

    gw.escalate_stale_closes()
    after_first = c.read_csv_rows(audit_path)
    gw.escalate_stale_closes()
    after_second = c.read_csv_rows(audit_path)

    rows = [row for row in after_second[before:]
            if row.get("event") == "CLOSE_FAULT"
            and row.get("status") == "MANUAL_REVIEW"
            and row.get("exchange_order_id") == "1001"]
    assert len(rows) == 1, rows
    assert "s-tol" in gw._standing_closes
    assert len(after_second) == len(after_first)


def test_rejected_tolerance_gtc_falls_through_to_close_recovery():
    gw = gateway(tolerance_pct=1.0, held=1.0, entry=100.0)
    calls = []
    gw._place_order = lambda exchange, sdk_coin, is_buy, size, limit_px, tif, reduce_only, *a, **k: (
        calls.append(dict(tif=tif, px=limit_px)) or
        {"status": "ok", "response": {"data": {"statuses": [{"error": "order rejected"}]}}}
    )
    old = c.follower_mid
    c.follower_mid = lambda coin: 90.0
    try:
        result = gw.send_if_allowed(intent())
    finally:
        c.follower_mid = old
    ok, status = result[:2]
    assert len(calls) == 1 and calls[0]["tif"] == "Gtc" and calls[0]["px"] == 100.0, calls
    assert not ok and status != "TOLERANCE_REST_AT_LEADER", result
    assert "s-tol" not in gw._standing_closes
    rows = c.read_csv_rows(c.RECONCILIATION_CSV)
    failures = [row for row in rows if row.get("event") == "EXIT_RECOVERY"
                and row.get("status") == "EXIT_RECOVERY_REQUIRED"
                and row.get("intent_id") == "i-tol"]
    assert failures and failures[-1].get("action") == "CRITICAL_CLOSE_FAILURE", failures


def _repeat_alert_rows(gw, monkeypatch):
    audit_path = c.RECONCILIATION_CSV
    before = len(c.read_csv_rows(audit_path))
    gw.escalate_stale_closes()
    rows = c.read_csv_rows(audit_path)[before:]
    return [r for r in rows if r.get("event") == "CLOSE_FAULT"
            and r.get("status") == "MANUAL_REVIEW"
            and r.get("exchange_order_id") == "1001"]

def test_standing_close_alert_repeats_after_31_minutes(monkeypatch):
    monkeypatch.setenv("HL_LIVE_CLOSE_FAULT_SEC", "120")
    monkeypatch.setenv("HL_LIVE_CLOSE_ALERT_REPEAT_SEC", "1800")
    gw = gateway(held=1.0)
    _seed_standing_close(gw, placed_ms=c.utc_now_ms() - 2_000_000)
    gw._close_fault_alerted = {"1001"}
    gw._close_fault_last_alert_ms = {"1001": c.utc_now_ms() - 1_860_000}
    assert len(_repeat_alert_rows(gw, monkeypatch)) == 1
    assert "s-tol" in gw._standing_closes

def test_standing_close_alert_does_not_repeat_after_5_minutes(monkeypatch):
    monkeypatch.setenv("HL_LIVE_CLOSE_FAULT_SEC", "120")
    monkeypatch.setenv("HL_LIVE_CLOSE_ALERT_REPEAT_SEC", "1800")
    gw = gateway(held=1.0)
    _seed_standing_close(gw, placed_ms=c.utc_now_ms() - 2_000_000)
    gw._close_fault_alerted = {"1001"}
    gw._close_fault_last_alert_ms = {"1001": c.utc_now_ms() - 300_000}
    assert _repeat_alert_rows(gw, monkeypatch) == []

    assert "s-tol" in gw._standing_closes

def test_standing_close_alert_repeats_again_after_another_31_minutes(monkeypatch):
    monkeypatch.setenv("HL_LIVE_CLOSE_FAULT_SEC", "120")
    monkeypatch.setenv("HL_LIVE_CLOSE_ALERT_REPEAT_SEC", "1800")
    gw = gateway(held=1.0)
    _seed_standing_close(gw, placed_ms=c.utc_now_ms() - 4_000_000)
    gw._close_fault_alerted = {"1001"}
    gw._close_fault_last_alert_ms = {"1001": c.utc_now_ms() - 1_860_000}
    assert len(_repeat_alert_rows(gw, monkeypatch)) == 1
    gw._close_fault_last_alert_ms["1001"] = c.utc_now_ms() - 1_860_000
    assert len(_repeat_alert_rows(gw, monkeypatch)) == 1
    assert "s-tol" in gw._standing_closes


def test_standing_close_alert_timestamp_survives_restart(monkeypatch):
    monkeypatch.setenv("HL_LIVE_CLOSE_FAULT_SEC", "120")
    monkeypatch.setenv("HL_LIVE_CLOSE_ALERT_REPEAT_SEC", "1800")
    gw = gateway(held=1.0)
    _seed_standing_close(gw, placed_ms=c.utc_now_ms() - 2_000_000)
    c.atomic_write_json(c.STANDING_CLOSES_FILE, dict(gw._standing_closes))
    assert len(_repeat_alert_rows(gw, monkeypatch)) == 1
    assert "s-tol" in gw._standing_closes
    saved = c.load_json(c.STANDING_CLOSES_FILE, {})
    assert saved["s-tol"].get("last_alert_ms"), saved

    fresh_seed = gateway(held=1.0)
    c.atomic_write_json(c.STANDING_CLOSES_FILE, saved)
    fresh = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), fresh_seed.ledger)
    assert fresh._standing_closes["s-tol"].get("last_alert_ms") == saved["s-tol"]["last_alert_ms"]
    assert _repeat_alert_rows(fresh, monkeypatch) == []
    assert "s-tol" in fresh._standing_closes

    saved["s-tol"]["last_alert_ms"] = c.utc_now_ms() - 1_860_000
    c.atomic_write_json(c.STANDING_CLOSES_FILE, saved)
    stale_seed = gateway(held=1.0)
    c.atomic_write_json(c.STANDING_CLOSES_FILE, saved)
    stale = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), stale_seed.ledger)
    assert len(_repeat_alert_rows(stale, monkeypatch)) == 1
    assert "s-tol" in stale._standing_closes

