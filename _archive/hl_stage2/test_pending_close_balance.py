#!/usr/bin/env python3
"""Pending-close balance (Boss-approved, 5 Dec): a follower close that is below the exchange minimum notional, or that
rounds to zero at the lot size, is NOT dropped. It is added to a persisted balance per wallet and coin
(PENDING_CLOSE_DEFERRED, an audit row each time). The balance is sent as one close once it reaches a whole lot and the
minimum notional. It is capped at the leader's cumulative close, clears on send or on a flat sleeve, and never opens
exposure. Sub-minimum ENTRY and ADD orders stay blocked as DUST_BELOW_MIN_NOTIONAL.
Drives the engine's real final wire gate (SenderGateway._validate_final_wire_order).
Run: HL_LIVE_ENV_FILE=/nonexistent python test_pending_close_balance.py"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
tmp = Path(tempfile.mkdtemp(prefix="pending_close_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LEADER_NETWORK": "testnet",
                   "HL_FOLLOWER_NETWORK": "testnet"})
import HL_Live_Copy_Service_Core as c
R = []
def check(n, ok, d=""):
    R.append(bool(ok)); print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))
A = "0x" + "a" * 40
c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"}, "wallets": {A: {"enabled": True, "mode": "ON"}}})
MIN = c.DEFAULT_MIN_NOTIONAL
PX = 100.0

def setup(coin, exchange_net):
    """A gateway whose exchange snapshot and ledger both read exchange_net for the coin."""
    led = c.ManualLedger(path=tmp / ("led_%s.json" % coin))
    g = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    led.coin_net = lambda k: exchange_net
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {coin: {"signed_size": exchange_net}}})
    g.pending_close.clear_all()
    return g

def intent(coin, lifecycle, side, size, px=PX):
    fill = c.LeaderFill("f", A, coin, side, px, size, c.utc_now_ms(), "T")
    reduce = lifecycle in {"EXIT", "REDUCE"}
    return c.Intent("i", fill, side, size, size * px, "ON", "fixed", "EXIT_ALLOWED" if reduce else "ENTRY_ALLOWED", lifecycle,
                    "s", "", "LONG", 1.0, 1.0, reduce, reduce, c.utc_now_ms(), "lifecycle=%s;" % lifecycle)

def resolved_for(coin):
    return {"ok": True, "sdk_coin": coin, "raw_coin": coin, "min_order_value_usd": MIN}

def gate(g, it, size, coin="BTC", px=PX):
    ok, info = g._validate_final_wire_order(it, resolved_for(coin), coin, size, px, {})
    return ok, str(info.get("terminal_state", ""))

tiny = MIN / 100.0 / 4            # notional MIN/4 at price 100: below the minimum, a partial close of a short of 15

# T1: sub-minimum partial close (~$2 notional) of a -15 net short returns PENDING_CLOSE_DEFERRED, not a dust drop
g = setup("BTC", -15.0)
ok, ts = gate(g, intent("BTC", "EXIT", "BUY", tiny), tiny)
check("T1_SUBMIN_PARTIAL_CLOSE_DEFERRED", ok is False and ts == "PENDING_CLOSE_DEFERRED", (ok, ts))
check("T1_BALANCE_RECORDED_NOT_DROPPED", abs(g.pending_close.balance(A, "BTC") - tiny) < 1e-12,
      g.pending_close.balance(A, "BTC"))

# T2: a LIT close of 0.6 that rounds to zero at the lot size returns PENDING_CLOSE_DEFERRED, not INVALID_WIRE_SIZE
g = setup("LIT", -15.0)
res = g._pending_close_defer(intent("LIT", "EXIT", "BUY", 0.6, px=1.0), "LIT", 0.6, 1.0, {}, "close rounds to zero")
info = res[1] if isinstance(res, tuple) and len(res) == 2 else (res or {})
ts2 = str(info.get("terminal_state", "")) if isinstance(info, dict) else ""
check("T2_ZERO_ROUNDED_CLOSE_DEFERRED", ts2 == "PENDING_CLOSE_DEFERRED" and abs(g.pending_close.balance(A, "LIT") - 0.6) < 1e-12,
      (ts2, g.pending_close.balance(A, "LIT")))

# T3: sub-minimum ENTRY and ADD orders are still blocked as dust (the minimum is ENTRY/ADD only, and still applies)
g = setup("BTC", 0.0)
ok, ts = gate(g, intent("BTC", "ENTRY", "BUY", tiny), tiny)
check("T3_SUBMIN_ENTRY_STILL_BLOCKED", ok is False and ts == "DUST_BELOW_MIN_NOTIONAL", (ok, ts))
g = setup("BTC", 1.0)
ok, ts = gate(g, intent("BTC", "ADD", "BUY", tiny), tiny)
check("T3_SUBMIN_ADD_STILL_BLOCKED", ok is False and ts == "DUST_BELOW_MIN_NOTIONAL", (ok, ts))

# T4: balance accumulates over 12 leader closes; the total sent is at most the leader's cumulative close
g = setup("BTC", -15.0)
sz_dec = 4
s = MIN / 400.0                    # 0.025 at price 100: notional 2.5, sub-minimum each time
cum = 0.0
sent_total = 0.0
sent_rounds = 0
for i in range(12):
    cum += s
    # the caller merges the held balance first; only when the merged close is a whole lot does it go out
    merged, consumed = g._merge_pending_close(intent("BTC", "EXIT", "BUY", s), s, sz_dec, PX, {})
    if consumed > 0:
        ok_m, ts_m = gate(g, intent("BTC", "EXIT", "BUY", merged), merged)
        check("T4_MERGED_LOT_PASSES_GATE_%02d" % i, ok_m is True, (ok_m, ts_m))
        g._pending_close_settle_sent(intent("BTC", "EXIT", "BUY", s), {"pending_close_merged": consumed,
                                                                      "pending_close_base": s}, merged)
        sent_total += merged
        sent_rounds += 1
    else:
        ok, ts = gate(g, intent("BTC", "EXIT", "BUY", s), s)
        check("T4_CLOSE_%02d_DEFERRED" % i, ok is False and ts == "PENDING_CLOSE_DEFERRED", (ok, ts))
bal = g.pending_close.balance(A, "BTC")
check("T4_SENT_AT_LEAST_ONCE_WHEN_LOT_REACHED", sent_rounds >= 1, (sent_rounds, sent_total))
check("T4_SENT_TOTAL_CAPPED_AT_LEADER_CUMULATIVE", sent_total <= cum + 1e-9, (sent_total, cum))
check("T4_BALANCE_EQUALS_CUMULATIVE_MINUS_SENT", abs(bal - (cum - sent_total)) < 1e-9, (bal, cum, sent_total))

# T5: a close from a flat sleeve never opens a reverse position: nothing is deferred and the gate blocks it
g = setup("BTC", 0.0)
ok, ts = gate(g, intent("BTC", "EXIT", "SELL", tiny), tiny)
check("T5_FLAT_SLEEVE_CLOSE_NEVER_OPENS", ok is False and abs(g.pending_close.balance(A, "BTC")) < 1e-12, (ok, ts))

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False))); sys.exit(1 if False in R else 0)
