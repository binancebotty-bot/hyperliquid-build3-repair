#!/usr/bin/env python3
"""The startup release sweep THROUGH THE REAL SEND GATE, with a recording mock exchange.

The branch's own test injects `send=`, so it never proves the sweep reaches the exchange. Here the
sweep is called with no send argument, so it uses self.send_if_allowed, and only the innermost
physical order call (_place_order) is replaced by a recorder that returns a filled response.

Proves: the four parked rows each pass the credential and SDK client path and reach the exchange
once as closing intents, at least the parked amount and never beyond the sleeve; balances zeroed
and the once-per-row marker persisted. The existing C5 close wire may be non-reduce-only.
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
tmp = Path(tempfile.mkdtemp(prefix="release_gate_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent",
                   "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
                   "HL_LIVE_HL_PRIVATE_KEY": "mock-sender-configured"})
import HL_Live_Copy_Service_Core as c


class SDKAccount:
    @staticmethod
    def from_key(private_key):
        return object()


class SDKExchange:
    def __init__(self, account, **kwargs):
        self.session = None
        self.info = None


c.HLAccount = SDKAccount
c.HLExchange = SDKExchange

R = []


def check(n, ok, d=""):
    R.append(bool(ok))
    print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))


LEADER = "0x06ee56c1682ee8a6b504a0ebef23ec27766449e0"
c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"},
                                         "wallets": {LEADER: {"enabled": True, "mode": "ON"}}})
NET = {"ARB": -118.6, "ADA": -98.0, "ONDO": -53.0, "POL": -196.0}
MIDS = {"ARB": 0.10628, "ADA": 0.12958, "ONDO": 0.22688, "POL": 0.060888}
ROWS = [("ARB", 83.82043065, 1796721372492), ("ADA", 42.46521932, 1796724151142),
        ("ONDO", 17.80152672, 1796724165985), ("POL", 76.4958124, 1796724177424)]
NOW = 1796800000000
MARKER = c.PENDING_CLOSE_FILE.with_name("pending_close_released.json")


class Exchange:
    def __init__(self):
        self.orders = []

    def __call__(self, exchange, coin, is_buy, size, price, tif, reduce_only, *a, **kw):
        self.orders.append({"coin": coin, "is_buy": is_buy, "size": size, "px": price,
                            "tif": tif, "reduce_only": reduce_only})
        # totalSz matters: since 5764505a the parked balance leaves only on the CONFIRMED filled size.
        return {"status": "ok", "response": {"data": {"statuses": [{"filled": {
            "oid": "mock-%d" % len(self.orders), "totalSz": str(size), "avgPx": str(price)}}]}}}


def world():
    if MARKER.exists():
        MARKER.unlink()
    led = c.ManualLedger(path=tmp / "led_gate.json")
    g = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    led.coin_net = lambda k: NET.get(k, 0.0)
    led.sleeve = lambda w, k: {"signed_size": NET.get(k, 0.0)}
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE,
                        {"positions_by_coin": {k: {"signed_size": v} for k, v in NET.items()}})
    g.pending_close.clear_all()
    for coin, amt, ts in ROWS:
        g.pending_close.add(LEADER, coin, "BUY", amt, ts)
    # The real gate builds ownership from _manual_sleeves_for_coin, not from ledger.sleeve().
    g._manual_sleeves_for_coin = lambda k: [(LEADER, {"signed_size": NET.get(k, 0.0)})]
    # Real symbol resolution reads the asset-universe snapshot; seed it rather than stubbing resolution.
    c.atomic_write_json(c.ASSET_UNIVERSE_SNAPSHOT_FILE, {"symbols": {
        k: {"canonical_coin": k, "sdk_coin": k, "szDecimals": 4, "price_max_decimals": 5,
            "tradable_by_sender": True} for k in NET}})
    g._asset_snapshot_loaded = False  # the ctor already loaded an empty snapshot; force a re-read of ours
    g._load_asset_universe_snapshot()
    g._ensure_margin_mode = lambda *a, **k: None
    g.sender_key_invalid = False
    g.cfg.send_mode_now = lambda: "ON"
    g.cfg.master_switch_now = lambda: True
    return g


def mid(coin):
    return MIDS.get(coin, 0.0)


c.follower_mid = mid
g = world()
ex = Exchange()
g._place_order = ex
asserters = {}
out = g.release_parked_min_notional_closes(mid_fn=mid, now_ms=NOW)

check("E1_EVERY_ROW_REACHES_THE_EXCHANGE", len(ex.orders) == 4, (len(ex.orders), out))
check("E2_ALL_ORDERS_CLOSE_THE_SHORT", all(o["is_buy"] for o in ex.orders), [o["is_buy"] for o in ex.orders])
check("E3_CLOSES_FOLLOW_C5_NOT_REDUCE_ONLY", all(o["reduce_only"] is False for o in ex.orders),
      [(o["coin"], o["reduce_only"]) for o in ex.orders])
# C5: closes go out NOT reduce-only on purpose (the follower may need to flip). The engine therefore treats
# "reduce-only" as intent, not wire, and the safety of this sweep rests on the size cap (E4/E5) instead.
check("E4_SIZE_AT_LEAST_PARKED", all(o["size"] >= ROWS[i][1] - 1e-9 for i, o in enumerate(ex.orders)),
      [(o["size"], ROWS[i][1]) for i, o in enumerate(ex.orders)])
check("E5_NEVER_BEYOND_POSITION", all(o["size"] <= abs(NET[o["coin"].replace("XYZ:", "")]) + 1e-6
                                      if o["coin"].replace("XYZ:", "") in NET else True for o in ex.orders),
      [(o["coin"], o["size"]) for o in ex.orders])
check("E6_BALANCES_ZEROED", all(abs(g.pending_close.balance(LEADER, k)) < 1e-12 for k in NET),
      {k: g.pending_close.balance(LEADER, k) for k in NET})
marker = c.load_json(MARKER, {})
check("E7_MARKER_PERSISTED_ONCE_PER_ROW", isinstance(marker, dict) and len(marker) == 4, marker)

again = Exchange()
g._place_order = again
g.release_parked_min_notional_closes(mid_fn=mid, now_ms=NOW + 1000)
check("E8_SECOND_STARTUP_SENDS_NOTHING", len(again.orders) == 0, len(again.orders))

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
sys.exit(1 if R.count(False) else 0)
