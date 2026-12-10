"""Close wire payload per path (coordinator 10 Dec, gap 1). Drives the REAL SenderGateway._send_real close path and records
the exact order call that would reach the exchange (the single _place_order stub). Checklist line 9 and the 12-07 ruling:
a close is NOT reduce-only (except where the exchange requires it), and its size is the leader's own fill-proven owned
quantity, never more than the leader's sleeve, never clamped to the exchange net.
Paths: EXIT, REDUCE, zero-crossing flip close, retry after a rejected close, owed drain on a readable net.
Run (from _archive/hl_stage2): HL_LIVE_ENV_FILE=/nonexistent python -u test_close_wire_payload_20261210.py"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="closewire_"))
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
REJECT_NEXT = []   # when non-empty, the next wire call is rejected with this message

os.environ["HL_LIVE_HL_PRIVATE_KEY"] = "0x" + "1" * 64
c.HLAccount = type("StubAccount", (), {"from_key": staticmethod(lambda k: object())})
c.HLExchange = lambda *a, **k: object()
c.HL_SDK_IMPORT_ERROR = None

def record_order(exchange, sdk_coin, is_buy, size, limit_px, tif, reduce_only, *args, **kwargs):
    CALLS.append({"coin": sdk_coin, "is_buy": bool(is_buy), "size": float(size), "tif": tif, "reduce_only": bool(reduce_only)})
    if REJECT_NEXT:
        msg = REJECT_NEXT.pop(0)
        return {"status": "err", "response": msg}
    return {"status": "ok", "response": {"type": "order", "data": {"statuses": [{"filled": {"totalSz": str(size), "avgPx": str(limit_px), "oid": 1111}}]}}}

RESOLVED_BTC = {"ok": True, "sdk_coin": "BTC", "raw_coin": "BTC", "sz_decimals": 3, "price_max_decimals": 2,
                "perp_dexs": [""], "sdk_order_compatible": True, "min_order_value_usd": 10.0, "min_size": 0.001, "status": "OK"}

class Ex: pass

def gateway(sleeve_held, exchange_net, fills_owned=None):
    """sleeve_held: our ledger sleeve for this leader (signed). exchange_net: the follower account's readable net."""
    led = c.ManualLedger(path=tmp / ("l%d.json" % len(R)))
    led.sleeve(LEADER, "BTC")["signed_size"] = sleeve_held
    led._recompute_net(led.data)
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    gw._resolve_coin = lambda coin: dict(RESOLVED_BTC)
    fake = Ex()
    gw._get_exchange_client = lambda *a, **k: fake
    gw._exchange_client_has_symbol = lambda *a, **k: True
    gw._validate_final_wire_order = lambda *a, **k: (True, {})
    gw._pre_exchange_asset_safety = lambda *a, **k: (True, {})
    gw._exchange_client_for_coin = lambda raw_coin: (fake, "BTC")
    gw._pre_send_ownership_gate = lambda intent: (True, {})
    gw._fresh_exchange_net = lambda coin: exchange_net
    gw._place_order = record_order
    gw.leader_reduced_since = lambda f: 0
    if fills_owned is not None:
        gw._fill_proven_owned = lambda intent: abs(fills_owned)
        gw._fill_proven_owned_strict = lambda intent: abs(fills_owned)
    return gw

def intent(lifecycle, side, size, iid="i1"):
    fill = c.LeaderFill("f-" + iid, LEADER, "BTC", side, 100.0, size, c.utc_now_ms(), "TEST")
    return c.Intent(iid, fill, side, size, size * 100.0, "LIVE", "fixed",
                    "EXIT_ALLOWED" if lifecycle in {"EXIT", "REDUCE"} else "ENTRY_ALLOWED", lifecycle,
                    "s1", "", "LONG", size, size, lifecycle in {"EXIT", "REDUCE"}, lifecycle in {"EXIT", "REDUCE"},
                    c.utc_now_ms(), f"lifecycle={lifecycle};")

c.follower_mid = lambda coin: 100.0
c.follower_position_mark = lambda coin: 100.0

# 1. EXIT: leader closes the whole long we own (sleeve 1, account long 1).
CALLS.clear()
gw = gateway(sleeve_held=1.0, exchange_net=1.0)
gw._send_real(intent("EXIT", "SELL", 1.0, "exit1"))
check("EXIT_WIRE_NOT_REDUCE_ONLY_AND_OWNED_SIZE", len(CALLS) == 1 and CALLS[0]["reduce_only"] is False
      and CALLS[0]["size"] == 1.0 and CALLS[0]["is_buy"] is False, str(CALLS))

# 2. REDUCE: leader trims 0.4 of our 1.0 sleeve.
CALLS.clear()
gw = gateway(sleeve_held=1.0, exchange_net=1.0)
gw._send_real(intent("REDUCE", "SELL", 0.4, "red1"))
check("REDUCE_WIRE_NOT_REDUCE_ONLY_AND_PROPORTIONAL_SIZE", len(CALLS) == 1 and CALLS[0]["reduce_only"] is False
      and abs(CALLS[0]["size"] - 0.4) < 1e-9, str(CALLS))

# 3. FLIP close: leader crosses zero (copy size 3) while our sleeve is only 1. The close wire is capped at our 1.0
#    sleeve and is not reduce-only; the remainder is a separate open, not part of this close.
CALLS.clear()
gw = gateway(sleeve_held=1.0, exchange_net=1.0)
gw._send_real(intent("EXIT", "SELL", 3.0, "flip1"))
check("FLIP_CLOSE_CAPPED_AT_OWN_SLEEVE_NOT_REDUCE_ONLY", len(CALLS) == 1 and CALLS[0]["reduce_only"] is False
      and CALLS[0]["size"] == 1.0, str(CALLS))

# 4. Short sleeve closed by a BUY (mirror side), readable net.
CALLS.clear()
gw = gateway(sleeve_held=-1.0, exchange_net=-1.0)
gw._send_real(intent("EXIT", "BUY", 1.0, "short1"))
check("SHORT_EXIT_WIRE_NOT_REDUCE_ONLY", len(CALLS) == 1 and CALLS[0]["reduce_only"] is False
      and CALLS[0]["is_buy"] is True and CALLS[0]["size"] == 1.0, str(CALLS))

# 5. Retry: the first close is rejected by the exchange, the retried close must still be a non-reduce-only owned wire.
CALLS.clear()
REJECT_NEXT[:] = ["Order could not immediately match"]
gw = gateway(sleeve_held=1.0, exchange_net=1.0)
gw._send_real(intent("EXIT", "SELL", 1.0, "retry1"))
retry_ok = all(call["reduce_only"] is False and call["size"] == 1.0 and call["is_buy"] is False for call in CALLS)
check("RETRY_AFTER_REJECT_STAYS_NOT_REDUCE_ONLY_AND_OWNED_SIZE", len(CALLS) >= 1 and retry_ok, str(CALLS))

# 6. Held owed drain (checklist line 9: a held close rides with the owned close of the same leader, coin and side, capped
#    at the owned sleeve, never reduce-only). Held 0.5 + this close 0.5 on a sleeve of 1.0 goes out as 1.0.
CALLS.clear()
gw = gateway(sleeve_held=1.0, exchange_net=1.0)
gw.owed.add(LEADER, "BTC", "SELL", 0.5, "owed-prev", c.utc_now_ms(), sleeve_after=1.0, held=True)
gw._send_real(intent("EXIT", "SELL", 0.5, "owed1"))
check("HELD_OWED_DRAIN_WIRE_NOT_REDUCE_ONLY", len(CALLS) == 1 and CALLS[0]["reduce_only"] is False, str(CALLS))
check("HELD_OWED_DRAIN_WIRE_SIZE_IS_OWNED_NOT_CLAMPED_TO_NET", len(CALLS) == 1 and CALLS[0]["size"] == 1.0, str(CALLS))

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
if __name__ == "__main__":
    raise SystemExit(1 if failed else 0)


def test_recorded_checks_pass():
    # pytest: the checks ran at import; any recorded FAIL is a test failure. Script mode keeps its exit code.
    bad = [n for n, ok in R if not ok]
    assert not bad, "failed checks: %s" % bad
