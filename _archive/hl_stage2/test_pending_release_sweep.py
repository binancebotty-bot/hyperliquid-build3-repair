#!/usr/bin/env python3
"""Startup release of parked min-notional closes (8 Dec 2026). Red-first.

Seeded from the four real pending_close_balance rows (leader 0x06ee56c1..., testnet follower):
  ARB 83.82043065 (created 1796721372492), ADA 42.46521932 (1796724151142),
  ONDO 17.80152672 (1796724165985), POL 76.4958124 (1796724177424); all BUY (closing shorts).
A recording send function stands in for the exchange; production still runs the real send gates.
Run: HL_LIVE_ENV_FILE=/nonexistent python test_pending_release_sweep.py
"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
tmp = Path(tempfile.mkdtemp(prefix="pending_release_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LEADER_NETWORK": "testnet",
                   "HL_FOLLOWER_NETWORK": "testnet"})
import HL_Live_Copy_Service_Core as c
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from fills_fixture import install_sleeve_owned  # test double: sleeve treated as fill-proven (see fills_fixture.py)
install_sleeve_owned(c)
R = []
def check(n, ok, d=""):
    R.append(bool(ok)); print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))
LEADER = "0x06ee56c1682ee8a6b504a0ebef23ec27766449e0"
c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"}, "wallets": {LEADER: {"enabled": True, "mode": "ON"}}})
NET = {"ARB": -118.6, "ADA": -98.0, "ONDO": -53.0, "POL": -196.0}
MIDS = {"ARB": 0.10628, "ADA": 0.12958, "ONDO": 0.22688, "POL": 0.060888}
ROWS = [("ARB", 83.82043065, 1796721372492), ("ADA", 42.46521932, 1796724151142),
        ("ONDO", 17.80152672, 1796724165985), ("POL", 76.4958124, 1796724177424)]
NOW = 1796800000000
MARKER = c.PENDING_CLOSE_FILE.with_name("pending_close_released.json")

def world(rows=ROWS, sleeves=None):
    if MARKER.exists():
        MARKER.unlink()
    sl = dict(NET if sleeves is None else sleeves)
    led = c.ManualLedger(path=tmp / "led_multi.json")
    g = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    led.coin_net = lambda k: NET.get(k, 0.0)
    led.sleeve = lambda w, k: {"signed_size": sl.get(k, 0.0)}
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {k: {"signed_size": v} for k, v in NET.items()}})
    g.pending_close.clear_all()
    for coin, amt, ts in rows:
        g.pending_close.add(LEADER, coin, "BUY", amt, ts)
    return g

def mid(coin):
    return MIDS.get(coin, 0.0)

def recorder(store, ok=True, reason="SENT"):
    def send(intent):
        store.append(intent)
        return ok, reason
    return send

def bal(g, coin):
    return g.pending_close.balance(LEADER, coin)

# 1. Each of the four real rows is re-armed once as a reduce-only EXIT of exactly the parked amount.
g = world()
sent = []
out = g.release_parked_min_notional_closes(send=recorder(sent), mid_fn=mid, now_ms=NOW)
check("FOUR_REAL_ROWS_RELEASED", len(sent) == 4 and len(out) == 4, (len(sent), out))
amounts = {coin: amt for coin, amt, _ in ROWS}
check("EACH_SENT_AT_PARKED_AMOUNT", all(abs(i.copy_size - amounts[i.fill.coin]) < 1e-9 for i in sent),
      [(i.fill.coin, i.copy_size) for i in sent])
check("EACH_IS_REDUCE_ONLY_EXIT", all(i.reduce_only_intended and c.classify_send_lifecycle(i) == "EXIT" for i in sent))
check("EACH_KEEPS_BUY_SIDE", all(i.copy_side == "BUY" for i in sent))
check("BALANCES_KEPT_OWED_UNTIL_FILL", all(abs(bal(g, k) - amounts[k]) < 1e-9 for k in amounts), {k: bal(g, k) for k in amounts})

# 2. A second sweep never repeats a row (persisted marker).
sent2 = []
g.release_parked_min_notional_closes(send=recorder(sent2), mid_fn=mid, now_ms=NOW + 1000)
check("SECOND_SWEEP_SENDS_NOTHING", len(sent2) == 0, len(sent2))

# 3. Double-count guard: while the send is in flight the balance is zero, so the merge path adds nothing.
g = world()
probe = {}
def merge_probe(intent):
    size = intent.copy_size
    wire, consumed = g._merge_pending_close(intent, size, None, intent.fill.price, {}, {})
    probe.update(wire=wire, consumed=consumed, size=size)
    return True, "SENT"
g.release_parked_min_notional_closes(send=merge_probe, mid_fn=mid, now_ms=NOW)
check("MERGE_DOES_NOT_RECOUNT_IN_FLIGHT_BALANCE", probe.get("consumed") == 0 and abs(probe.get("wire", 0) - probe.get("size", -1)) < 1e-12, probe)

# 3b. Mutation control: if the balance were NOT zeroed first, the merge WOULD count it again (the guard matters).
g = world(rows=[("ARB", 83.82043065, 1796721372492)])
merged = {}
probe_intent = g._release_intent(LEADER, "ARB", "BUY", 83.82043065, MIDS["ARB"], NOW)
probe_intent.notes = "lifecycle=EXIT;"  # an ordinary exit close: no release tag, so the merge is NOT skipped
_w, consumed_unguarded = g._merge_pending_close(probe_intent, 83.82043065, None, MIDS["ARB"], {}, {})
check("MUTATION_CONTROL_UNGUARDED_MERGE_WOULD_DOUBLE_COUNT", consumed_unguarded > 0, consumed_unguarded)

# 4. A refused send restores exactly what is missing, and the row is retried on the next startup.
g = world()
refused = []
g.release_parked_min_notional_closes(send=recorder(refused, ok=False, reason="REFUSED"), mid_fn=mid, now_ms=NOW)
check("REFUSED_SEND_RESTORES_EVERY_BALANCE", all(abs(bal(g, k) - amounts[k]) < 1e-9 for k in amounts), {k: bal(g, k) for k in amounts})
retry = []
g.release_parked_min_notional_closes(send=recorder(retry), mid_fn=mid, now_ms=NOW + 5)
check("REFUSED_ROWS_RETRIED_NEXT_STARTUP", len(retry) == 4, len(retry))

# 5. An exception after the send is attempted: no restore (outcome unknown, never double-sent), marker kept.
g = world()
def boom(intent):
    raise RuntimeError("exchange timeout")
g.release_parked_min_notional_closes(send=boom, mid_fn=mid, now_ms=NOW)
check("EXCEPTION_BALANCE_KEPT_OWED", all(abs(bal(g, k) - amounts[k]) < 1e-9 for k in amounts), {k: bal(g, k) for k in amounts})
again = []
g.release_parked_min_notional_closes(send=recorder(again), mid_fn=mid, now_ms=NOW + 5)
check("EXCEPTION_ROW_NEVER_RESENT", len(again) == 0, len(again))

# 6. Only min-notional rows: a balance worth at least the minimum is not touched.
g = world(rows=[("ARB", 150.0, 1796721372492)])
big = []
g.release_parked_min_notional_closes(send=recorder(big), mid_fn=mid, now_ms=NOW)
check("NON_MIN_NOTIONAL_ROW_UNTOUCHED", len(big) == 0 and abs(bal(g, "ARB") - 150.0) < 1e-12, (len(big), bal(g, "ARB")))

# 7. No fresh mid: stays parked, no marker written.
g = world()
nomid = []
g.release_parked_min_notional_closes(send=recorder(nomid), mid_fn=lambda k: 0.0, now_ms=NOW)
check("NO_FRESH_MID_STAYS_PARKED", len(nomid) == 0 and all(abs(bal(g, k) - amounts[k]) < 1e-9 for k in amounts))

# 8. Our sleeve is too small for the uplift: not sent, stays parked (sleeve cap applies).
g = world(rows=[("ARB", 83.82043065, 1796721372492)], sleeves={"ARB": -50.0})
capped = []
g.release_parked_min_notional_closes(send=recorder(capped), mid_fn=mid, now_ms=NOW)
check("SLEEVE_CAP_KEEPS_ROW_PARKED", len(capped) == 0 and abs(bal(g, "ARB") - 83.82043065) < 1e-9, (len(capped), bal(g, "ARB")))

print("SUMMARY %d/%d" % (sum(R), len(R)))
sys.exit(0 if all(R) else 1)
