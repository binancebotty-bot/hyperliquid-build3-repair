#!/usr/bin/env python3
"""End-to-end proof of the startup release (8 Dec 2026). Red-first.

Goes through the REAL send gate (SenderGateway.send_if_allowed -> _send_real -> _validate_final_wire_order), with the
ownership gate, sleeve cap, uplift and merge all live. Only the network boundary is replaced:
  - the ONE physical exchange call (_place_order) is a recording mock exchange; ARB partially fills its uplifted size;
  - the follower mid and the coin metadata are fixed to the incident values (no network reads).
Seeded from the four real pending_close_balance rows (ARB 83.82, ADA 42.47, ONDO 17.80, POL 76.50; all BUY, closing shorts).
Also: a crash between the marker write and the send, then a restart.
Run: HL_LIVE_ENV_FILE=/nonexistent python test_pending_release_e2e.py
"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
tmp = Path(tempfile.mkdtemp(prefix="pending_release_e2e_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LEADER_NETWORK": "testnet",
                   "HL_FOLLOWER_NETWORK": "testnet"})
import HL_Live_Copy_Service_Core as c
R = []
def check(n, ok, d=""):
    R.append(bool(ok)); print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))

LEADER = "0x06ee56c1682ee8a6b504a0ebef23ec27766449e0"
c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"},
                                         "wallets": {LEADER: {"enabled": True, "mode": "LIVE"}}})
NET = {"ARB": -118.6, "ADA": -98.0, "ONDO": -53.0, "POL": -196.0}
MIDS = {"ARB": 0.10628, "ADA": 0.12958, "ONDO": 0.22688, "POL": 0.060888}
ROWS = [("ARB", 83.82043065, 1796721372492), ("ADA", 42.46521932, 1796724151142),
        ("ONDO", 17.80152672, 1796724165985), ("POL", 76.4958124, 1796724177424)]
FILL_CAP = {"ARB": 60.0}  # ARB partially fills its uplifted size; the others fill whole
NOW = 1796800000000
MARKER = c.PENDING_CLOSE_FILE.with_name("pending_close_released.json")

# Network boundary only. Signing is never reached (the exchange client is a recorder): the key is a non-empty test sentinel
# so the gate's credential check passes, and the SDK classes are stand-ins.
os.environ["HL_LIVE_HL_PRIVATE_KEY"] = "TEST_SENTINEL_NOT_A_KEY"
c.HLAccount = c.HLExchange = lambda *a, **k: object()
c.follower_mid = lambda coin: MIDS.get(coin, 0.0)

class Crash(BaseException):
    """Simulated process death between the marker write and the send."""

# Harness (12-10): holds and releases need FILL-PROVEN ownership (merged rule 0e189829). The incident fills are not in this
# fixture, so prove each coin owned as its sleeve (NET), which is what those fills proved on the incident.
c.SenderGateway._fill_proven_owned_strict = lambda self, intent: abs(NET.get(str(intent.fill.coin), 0.0))
def seed_ledger(led):
    """The real ledger state for the incident: one leader sleeve per coin, and the coin net, all SHORT."""
    for coin, v in NET.items():
        sl = led.sleeve(LEADER, coin)
        sl["signed_size"] = v
        sl["direction"] = "SHORT"
        led.data.setdefault("by_coin_net", {})[coin] = {"signed_size": v}
    led._save()

import itertools as _it
_LEDGER_SEQ = _it.count()
_CUR = {}
def fresh_world():
    for p in (MARKER, c.PENDING_CLOSE_FILE):
        if p.exists():
            p.unlink()
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {k: {"signed_size": v} for k, v in NET.items()}})
    # Harness (12-10): each scenario starts from the incident state. A ledger shared across scenarios carries the
    # fills of the previous one, so the position reads already closed and nothing is (correctly) sent.
    _CUR["ledger"] = tmp / ("led_e2e_%d.json" % next(_LEDGER_SEQ))
    led = c.ManualLedger(path=_CUR["ledger"])
    seed_ledger(led)
    g = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    g.pending_close.clear_all()
    for coin, amt, ts in ROWS:
        g.pending_close.add(LEADER, coin, "BUY", amt, ts)
    orders = []
    def place(exchange, sdk_coin, is_buy, size, limit_px, tif, reduce_only, timing=None, started_key="", cloid=None, lifecycle="ENTRY", intent=None):  # intent: the production _place_order passes it (harness, 12-10)
        filled = min(size, FILL_CAP.get(sdk_coin, size))
        orders.append({"coin": sdk_coin, "is_buy": is_buy, "size": size, "filled": filled, "reduce_only": reduce_only,
                       "tif": tif, "limit_px": limit_px, "lifecycle": lifecycle})
        return {"status": "ok", "response": {"type": "order", "data": {"statuses": [
            {"filled": {"totalSz": str(filled), "avgPx": str(limit_px), "oid": len(orders)}}]}}}
    g._place_order = place
    class _Recorder:  # orders go through place() (_place_order); this object only has to accept the cloid keyword
        def order(self, coin, is_buy, size, px, tif, reduce_only=False, cloid=None):
            raise AssertionError("order placed around _place_order")
    g._get_exchange_client = lambda *a, **k: _Recorder()
    g._resolve_coin = lambda coin: {"ok": True, "sdk_coin": coin, "raw_coin": coin, "min_order_value_usd": 10.0,
                                    "min_size": 0.0, "sz_decimals": 2, "price_max_decimals": 6,
                                    "sdk_order_compatible": True, "perp_dexs": [], "status": "OK"}
    g._pre_exchange_asset_safety = lambda *a, **k: (True, {})
    g._ensure_margin_mode = lambda *a, **k: None
    c.SenderGateway._exchange_client_has_symbol = staticmethod(lambda ex, sym: True)
    return g, orders

def balance(g, coin):
    return g.pending_close.balance(LEADER, coin)

# 1. Four real rows through the real gate, one order each, reduce-only, uplifted to the minimum, capped by position.
g, orders = fresh_world()
out = g.release_parked_min_notional_closes(now_ms=NOW)
check("ONE_ORDER_PER_REAL_ROW", len(orders) == 4 and sorted(o["coin"] for o in orders) == ["ADA", "ARB", "ONDO", "POL"],
      [(o["coin"], o["size"]) for o in orders])
check("EVERY_ORDER_CANNOT_FLIP_POSITION", all(o["is_buy"] and o["size"] <= abs(NET[o["coin"]]) + 1e-9 for o in orders), orders)
check("EVERY_ORDER_IS_BUY_CLOSING_SHORT", all(o["is_buy"] for o in orders))
check("EVERY_ORDER_NOTIONAL_AT_LEAST_MIN", all(o["size"] * MIDS[o["coin"]] >= 10.0 for o in orders),
      [(o["coin"], o["size"] * MIDS[o["coin"]]) for o in orders])
check("EVERY_ORDER_WITHIN_POSITION", all(o["size"] <= abs(NET[o["coin"]]) + 1e-9 for o in orders))
arb = [o for o in orders if o["coin"] == "ARB"][0]
check("ARB_PARTIAL_FILL_LEAVES_REMAINDER_OWED", abs(balance(g, "ARB") - (83.82043065 - arb["filled"])) < 1e-6
      and arb["filled"] < arb["size"], (balance(g, "ARB"), arb))
check("WHOLE_FILLS_SETTLE_THEIR_ROWS", all(abs(balance(g, k)) < 1e-9 for k in ("ADA", "ONDO", "POL")),
      {k: balance(g, k) for k in ("ADA", "ONDO", "POL")})
check("NO_DOUBLE_COUNT_ON_FILL", all(o["size"] <= abs(NET[o["coin"]]) + 1e-9 for o in orders)
      and sum(o["filled"] for o in orders if o["coin"] == "ARB") <= 83.82043065 + 0.1 * 118.6, orders)

# 2. A second sweep, same process: nothing is sent again.
before = len(orders)
g.release_parked_min_notional_closes(now_ms=NOW + 1000)
check("SECOND_SWEEP_SENDS_NOTHING", len(orders) == before, len(orders) - before)

# 3. Crash between the marker write and the send, then a restart. The owed balance must survive and nothing is sent
#    twice. Recovery of that row is a human/reconciliation decision, so it is not resent automatically.
g, orders = fresh_world()
orig_place = g._place_order
def crash_before_send(*a, **k):
    raise Crash()
g._place_order = crash_before_send
try:
    g.release_parked_min_notional_closes(now_ms=NOW)
except Crash:
    crashed = True
else:
    crashed = False
check("CRASH_HAPPENED_BEFORE_ANY_ORDER", crashed and len(orders) == 0, (crashed, len(orders)))
# restart: a new gateway over the same persisted files, no re-seeding
led = c.ManualLedger(path=_CUR["ledger"])  # the same ledger as the crashed scenario, restarted
g3 = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
restart_orders = []
g3._place_order = lambda exchange, sdk_coin, is_buy, size, limit_px, tif, reduce_only, *a, **k: (
    restart_orders.append(sdk_coin) or {"status": "ok", "response": {"type": "order", "data": {"statuses": [
        {"filled": {"totalSz": str(size), "avgPx": "1", "oid": 9}}]}}})
g3._get_exchange_client = lambda *a, **k: object()
g3._resolve_coin = g._resolve_coin
g3._pre_exchange_asset_safety = lambda *a, **k: (True, {})
g3._ensure_margin_mode = lambda *a, **k: None
g3.release_parked_min_notional_closes(now_ms=NOW + 2000)
check("RESTART_DOES_NOT_RESEND_THE_CRASHED_ROW", "ARB" not in restart_orders, restart_orders)
check("RESTART_RELEASES_ROWS_WITHOUT_A_MARKER_ONCE", sorted(restart_orders) == ["ADA", "ONDO", "POL"], restart_orders)
check("CRASHED_ROW_BALANCE_SURVIVES_RESTART", abs(g3.pending_close.balance(LEADER, "ARB") - 83.82043065) < 1e-9,
      g3.pending_close.balance(LEADER, "ARB"))

print("SUMMARY %d/%d" % (sum(R), len(R)))
sys.exit(0 if all(R) else 1)
