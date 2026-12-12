"""C-01 (coordinator 23:54Z): a close with no usable follower mid is never rejected (Boss line 5: closes never blocked;
line 8: a refused close rests at the leader's price and stays owed until flat). Entries keep the fresh-mid rule.
Run from _archive/hl_stage2: python -u test_core_c01_close_no_mid.py"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="c01_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0", "HL_LIVE_PREWARM_SYMBOL_META": "0",
    "HL_LIVE_PREWARM_SDK_CLIENT": "0", "HL_LIVE_HOT_SEND_WORKERS": "1", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
    "HL_LIVE_MISSED_ENTRY_RULE": "1",
})
import HL_Live_Copy_Service_Core as c

R = []
def check(n, ok, d=""):
    R.append((n, bool(ok))); print(("PASS" if ok else "FAIL"), n, d); print("RESULT::%s_%s" % (n, "PASS" if ok else "FAIL"))

LEADER = "0x" + "a" * 40
CALLS = []

def record_order(exchange, sdk_coin, is_buy, size, limit_px, tif, reduce_only, *args, **kwargs):
    CALLS.append({"coin": sdk_coin, "is_buy": is_buy, "size": size, "px": limit_px, "tif": tif, "reduce_only": bool(reduce_only)})
    return {"status": "ok", "response": {"data": {"statuses": [{"filled": {"oid": "c01-test"}}]}}}

os.environ["HL_LIVE_HL_PRIVATE_KEY"] = "0x" + "1" * 64        # dummy key; the order call is stubbed
c.HLAccount = type("StubAccount", (), {"from_key": staticmethod(lambda k: object())})
c.HLExchange = lambda *a, **k: object()
c.HL_SDK_IMPORT_ERROR = None

class FakeExchange:
    def order(self, coin, is_buy, size, px, tif, reduce_only=False):
        CALLS.append({"coin": coin, "is_buy": is_buy, "size": size, "px": px,
                      "tif": (tif.get("limit") or {}).get("tif"), "reduce_only": reduce_only})
        return {"status": "ok", "response": {"type": "order", "data": {"statuses": [
            {"filled": {"totalSz": str(size), "avgPx": str(px), "oid": 1111}}]}}}
    def cancel(self, coin, oid):
        return {"status": "ok", "response": {"type": "cancel", "data": {"statuses": ["success"]}}}

RESOLVED_BTC = {"ok": True, "sdk_coin": "BTC", "raw_coin": "BTC", "sz_decimals": 3, "price_max_decimals": 2,
                "perp_dexs": [""], "sdk_order_compatible": True, "min_order_value_usd": 10.0, "min_size": 0.001, "status": "OK"}

def gateway(size_held=1.0, adverse=None, switch_off=False):
    led = c.ManualLedger(path=tmp / ("l%d.json" % len(R)))
    led.sleeve(LEADER, "BTC")["signed_size"] = size_held
    led._recompute_net(led.data)
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    gw._resolve_coin = lambda coin: dict(RESOLVED_BTC)
    fake = FakeExchange()
    gw._get_exchange_client = lambda *a, **k: fake
    gw._exchange_client_has_symbol = lambda *a, **k: True
    gw._validate_final_wire_order = lambda *a, **k: (True, {})
    gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
    gw._exchange_client_for_coin = lambda raw_coin: (fake, "BTC")
    gw._pre_send_ownership_gate = lambda intent: (True, {})
    gw._fresh_exchange_net = lambda coin: size_held   # a readable account that holds our sleeve
    gw._place_order = record_order     # the order call is the only stub on the wire; everything before it is real
    gw.leader_reduced_since = lambda f: 0
    if adverse is not None:
        gw.cfg.max_close_adverse_diff_pct = lambda: adverse
    if switch_off:
        gw.cfg.send_mode_now = lambda: "OFF"
        gw.cfg.master_switch_now = lambda: False
    return gw

def intent(lifecycle, side, size):
    fill = c.LeaderFill("f1", LEADER, "BTC", side, 100.0, size, c.utc_now_ms(), "TEST")
    return c.Intent("i1", fill, side, size, size * 100.0, "LIVE", "fixed",
                    "EXIT_ALLOWED" if lifecycle in {"EXIT", "REDUCE"} else "ENTRY_ALLOWED", lifecycle,
                    "s1", "", "LONG", size, size, lifecycle in {"EXIT", "REDUCE"}, lifecycle in {"EXIT", "REDUCE"},
                    c.utc_now_ms(), f"lifecycle={lifecycle};")

NOMID = lambda coin: 0.0
def no_mid_everywhere():
    c.follower_mid = NOMID
    c.follower_mid_snapshot = lambda coin: (0.0, None)
    c.follower_position_mark = NOMID
c_orig = (c.follower_mid, c.follower_mid_snapshot, c.follower_position_mark, c.FOLLOWER_NETWORK)
def restore():
    c.follower_mid, c.follower_mid_snapshot, c.follower_position_mark, c.FOLLOWER_NETWORK = c_orig

# site 1: cross-network close with no follower mid (fresh_required is true for every cross-network order)
c.FOLLOWER_NETWORK = "testnet-other"
no_mid_everywhere()
CALLS.clear()
gw = gateway()
ok, status, res = gw._send_real(intent("EXIT", "SELL", 1.0))
check("C01_CROSS_NET_CLOSE_WITHOUT_MID_IS_NOT_REJECTED", status != "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_UNAVAILABLE"
      and len(CALLS) == 1 and CALLS[0]["reduce_only"] is False, f"{status} calls={CALLS}")  # Boss 30 Nov: closes not reduce-only
restore()

# site 2: same network, adverse-diff control on, no follower mid
c.follower_mid = NOMID
c.follower_position_mark = NOMID
CALLS.clear()
gw = gateway(adverse=0.5)
ok, status, res = gw._send_real(intent("EXIT", "SELL", 1.0))
check("C01_ADVERSE_CONTROL_WITHOUT_MID_IS_NOT_REJECTED", status != "SEND_NOT_ATTEMPTED_CLOSE_ADVERSE_DIFF" and len(CALLS) == 1,
      f"{status} calls={CALLS}")
restore()

# entries keep the fresh-mid rule
c.FOLLOWER_NETWORK = "testnet-other"
no_mid_everywhere()
CALLS.clear()
gw = gateway()
ok, status, res = gw._send_real(intent("ENTRY", "BUY", 1.0))
check("C01_ENTRY_WITHOUT_FRESH_MID_STILL_REJECTED", status == "SEND_NOT_ATTEMPTED_FOLLOWER_PRICE_UNAVAILABLE" and CALLS == [],
      f"{status} calls={CALLS}")
restore()

# regression: a close with a mid still goes out the same way
c.follower_mid = lambda coin: 100.0
CALLS.clear()
gw = gateway()
ok, status, res = gw._send_real(intent("EXIT", "SELL", 1.0))
check("C01_CLOSE_WITH_MID_UNCHANGED", len(CALLS) == 1 and CALLS[0]["reduce_only"] is False, f"{status} {CALLS}")
restore()

# send OFF: nothing is sent, close or not, with or without a mid
CALLS.clear()
gw = gateway(switch_off=True)
ok, status = gw.send_if_allowed(intent("EXIT", "SELL", 1.0))
check("C01_SEND_OFF_CLOSE_STILL_SENDS_NOTHING", CALLS == [], f"{status} calls={CALLS}")

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
if __name__ == "__main__":
    raise SystemExit(1 if failed else 0)


def test_recorded_checks_pass():
    # pytest: the checks ran at import; any recorded FAIL is a test failure. Script mode keeps its exit code.
    bad = [n for n, ok in R if not ok]
    assert not bad, "failed checks: %s" % bad
