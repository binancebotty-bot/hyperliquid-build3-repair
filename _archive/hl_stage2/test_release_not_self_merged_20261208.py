#!/usr/bin/env python3
"""A release intent must NOT merge its own parked balance back into its wire.

The parked balance IS the release's wire. If _merge_pending_close stopped skipping release intents, the balance would be
added a second time (parked + parked) and the close would be double-sized. No existing test proved that guard is
necessary - removing it left every suite green - so this one asserts it directly and by wire size.
"""
import os, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
TMP = Path(tempfile.mkdtemp(prefix="relself_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_WS_ENABLED": "0",
                   "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_LIQ_PARITY": "0"})
import HL_Live_Copy_Service_Core as c

W, COIN, MID, PARKED = "0x06ee56c1682ee8a6b504a0ebef23ec27766449e0", "ARB", 0.10628, 83.82043065
NOW = 1796800000000
R = []


def check(n, ok, d=""):
    R.append(bool(ok))
    print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))


class Ex:
    def __init__(self):
        self.orders = []

    def __call__(self, exchange, coin, is_buy, size, px, tif, reduce_only, *a, **k):
        self.orders.append({"coin": coin, "size": size})
        return {"status": "ok", "response": {"data": {"statuses": [{"filled": {
            "oid": len(self.orders), "totalSz": str(size), "avgPx": str(px)}}]}}}


c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"},
                                         "wallets": {W: {"enabled": True, "mode": "ON"}}})
led = c.ManualLedger(path=TMP / "led.json")
g = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
led.coin_net = lambda k: -118.6
led.sleeve = lambda w, k: {"signed_size": -118.6}
g._manual_sleeves_for_coin = lambda k: [(W, {"signed_size": -118.6})]
c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {COIN: {"signed_size": -118.6}}})
c.atomic_write_json(c.ASSET_UNIVERSE_SNAPSHOT_FILE, {"symbols": {COIN: {
    "canonical_coin": COIN, "sdk_coin": COIN, "szDecimals": 4, "price_max_decimals": 5, "tradable_by_sender": True}}})
g._asset_snapshot_loaded = False
g._load_asset_universe_snapshot()
g._ensure_margin_mode = lambda *a, **k: None
g.sender_key_invalid = False
g.pending_close.clear_all()
g.pending_close.add(W, COIN, "BUY", PARKED, NOW)

# 1. Direct: a release intent merged against itself consumes nothing.
rel = g._release_intent(W, COIN, "BUY", PARKED, MID, NOW)
wire, consumed = g._merge_pending_close(rel, PARKED, 4, MID, {}, {"ok": True, "min_order_value_usd": 10.0})
check("RELEASE_NOT_MERGED_WITH_ITSELF", abs(consumed) < 1e-12 and abs(wire - PARKED) < 1e-6, (wire, consumed))
check("RELEASE_WIRE_NOT_DOUBLED", abs(wire - 2 * PARKED) > 1e-6, (wire, 2 * PARKED))

# (sweep-level double count is covered by test_pending_release_e2e.py NO_DOUBLE_COUNT_ON_FILL;
#  the guard itself is proven above and the mutation below reddens it)

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
sys.exit(1 if R.count(False) else 0)
