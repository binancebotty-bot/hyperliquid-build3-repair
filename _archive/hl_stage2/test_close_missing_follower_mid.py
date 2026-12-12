"""A close is never blocked for lack of a follower mid: with BOTH follower mids missing (the fresh allMids mid and the
follower position mark), the close still sends and is priced from the leader's fill price (within the marketable band).
Entries with no fresh follower mid are still refused. Run from _archive/hl_stage2: python -u test_close_missing_follower_mid.py"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="closemid_"))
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
CALLS = []
LEADER_FILL_PX = 100.0
c.HLAccount = type("StubAccount", (), {"from_key": staticmethod(lambda k: object())})
c.HLExchange = lambda *a, **k: object()
c.HL_SDK_IMPORT_ERROR = None

class FakeExchange:
    def order(self, coin, is_buy, size, px, tif, reduce_only=False):
        CALLS.append({"coin": coin, "is_buy": is_buy, "size": size, "px": px, "reduce_only": bool(reduce_only)})
        return {"status": "ok", "response": {"type": "order", "data": {"statuses": [
            {"filled": {"totalSz": str(size), "avgPx": str(px), "oid": 2222}}]}}}
    def cancel(self, coin, oid):
        return {"status": "ok", "response": {"type": "cancel", "data": {"statuses": ["success"]}}}

RESOLVED_BTC = {"ok": True, "sdk_coin": "BTC", "raw_coin": "BTC", "sz_decimals": 3, "price_max_decimals": 2,
                "perp_dexs": [""], "sdk_order_compatible": True, "min_order_value_usd": 10.0, "min_size": 0.001, "status": "OK"}

def gateway(size_held=1.0):
    led = c.ManualLedger(path=tmp / ("l%d.json" % len(R)))
    led.sleeve(LEADER, "BTC")["signed_size"] = size_held
    led._recompute_net(led.data)
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    fake = FakeExchange()
    gw._resolve_coin = lambda coin: dict(RESOLVED_BTC)
    gw._get_exchange_client = lambda *a, **k: fake
    gw._exchange_client_has_symbol = lambda *a, **k: True
    gw._validate_final_wire_order = lambda *a, **k: (True, {})
    gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
    gw._exchange_client_for_coin = lambda raw_coin: (fake, "BTC")
    gw._pre_send_ownership_gate = lambda intent: (True, {})
    gw._fresh_exchange_net = lambda coin: size_held
    gw._place_order = record_order
    gw.leader_reduced_since = lambda f: 0
    return gw

def record_order(exchange, sdk_coin, is_buy, size, limit_px, tif, reduce_only, *args, **kwargs):
    CALLS.append({"coin": sdk_coin, "is_buy": is_buy, "size": size, "px": limit_px, "reduce_only": bool(reduce_only)})
    return {"status": "ok", "response": {"data": {"statuses": [{"filled": {"oid": "closemid-test"}}]}}}

def intent(lifecycle, side, size):
    fill = c.LeaderFill("f1", LEADER, "BTC", side, LEADER_FILL_PX, size, c.utc_now_ms(), "TEST")
    closing = lifecycle in {"EXIT", "REDUCE"}
    return c.Intent("i1", fill, side, size, size * LEADER_FILL_PX, "LIVE", "fixed",
                    "EXIT_ALLOWED" if closing else "ENTRY_ALLOWED", lifecycle,
                    "s1", "", "LONG", size, size, closing, closing, c.utc_now_ms(), f"lifecycle={lifecycle};")

def run_checks():
    """Runs the checks once; returns the list of failed check names."""
    R.clear()
    CALLS.clear()
    # Both follower mids missing: the fresh allMids mid returns 0, and the follower position mark returns 0 too.
    MARK_CALLS = []
    def no_mid(coin):
        return 0.0
    def no_mark(coin):
        MARK_CALLS.append(coin)
        return 0.0

    orig = (c.follower_mid, c.follower_mid_snapshot, c.follower_position_mark, c.FOLLOWER_NETWORK)
    c.FOLLOWER_NETWORK = "testnet-other"   # cross-network: a fresh follower price is required for every order
    c.follower_mid, c.follower_position_mark = no_mid, no_mark
    c.follower_mid_snapshot = lambda coin: (0.0, None)
    try:
        CALLS.clear(); MARK_CALLS.clear()
        gw = gateway()
        bps = gw.cfg.marketable_bps()
        ok, status, res = gw._send_real(intent("EXIT", "SELL", 1.0))
        check("CLOSE_WITH_BOTH_MIDS_MISSING_IS_NOT_BLOCKED", status != "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_UNAVAILABLE"
              and len(CALLS) == 1, f"status={status} calls={CALLS}")
        check("CLOSE_TRIED_POSITION_MARK_FALLBACK_FIRST", MARK_CALLS == ["BTC"], f"mark_calls={MARK_CALLS}")
        if CALLS:
            px = CALLS[0]["px"]
            floor_px = LEADER_FILL_PX * (1.0 - bps / 10000.0)
            check("CLOSE_PRICED_FROM_LEADER_FILL_WITHIN_BAND",
                  CALLS[0]["reduce_only"] is False and floor_px - 0.011 <= px <= LEADER_FILL_PX + 1e-9,
                  f"px={px} band=[{floor_px:.2f}, {LEADER_FILL_PX}] bps={bps}")
        else:
            check("CLOSE_PRICED_FROM_LEADER_FILL_WITHIN_BAND", False, f"no order sent status={status}")
        CALLS.clear()
        gw = gateway()
        ok, status, res = gw._send_real(intent("ENTRY", "BUY", 1.0))
        check("ENTRY_WITH_NO_FRESH_FOLLOWER_MID_STILL_REFUSED", status == "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_UNAVAILABLE" and CALLS == [],
              f"status={status} calls={CALLS}")
    finally:
        c.follower_mid, c.follower_mid_snapshot, c.follower_position_mark, c.FOLLOWER_NETWORK = orig

    return [n for n, ok in R if not ok]


def test_close_sends_with_both_follower_mids_missing():
    failed = run_checks()
    assert failed == [], "failed checks: %s" % failed


if __name__ == "__main__":
    failed = run_checks()
    print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
    raise SystemExit(1 if failed else 0)
