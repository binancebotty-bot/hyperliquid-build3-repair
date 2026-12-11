#!/usr/bin/env python3
"""The parked remainder after a PARTIAL release fill must merge into the NEXT ordinary leader close.

The branch proves "remainder stays owed". It never proves the remainder is picked up, which is the difference between
owed and stranded. Here: release ARB with a partial fill, then plan an ordinary leader close on the same coin and show
the merge path carries the leftover into that close's wire.
"""
import os, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
TMP = Path(tempfile.mkdtemp(prefix="relmerge_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_WS_ENABLED": "0",
                   "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_LIQ_PARITY": "0",
                   "HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64})
import sys as _iso_sys, os as _iso_os
_iso_sys.path.insert(0, _iso_os.path.dirname(_iso_os.path.abspath(__file__)))
import _test_isolation  # noqa: F401  (test data and network isolation)
import HL_Live_Copy_Service_Core as c

# Local SDK doubles (as in test_release_through_real_gate): the physical order call is the recorder below, and the
# test must never reach a live host.
class _SDKAccount:
    @staticmethod
    def from_key(private_key):
        return object()


class _SDKExchange:
    def __init__(self, account, **kwargs):
        self.session = None
        self.info = None


c.HLAccount = _SDKAccount
c.HLExchange = _SDKExchange
W = "0x06ee56c1682ee8a6b504a0ebef23ec27766449e0"
COIN, MID, PARKED = "ARB", 0.10628, 83.82043065
FILLED = 60.0
NOW = 1796800000000
R = []


def check(n, ok, d=""):
    R.append(bool(ok))
    print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))


class Ex:
    def __init__(self):
        self.orders = []

    def __call__(self, exchange, coin, is_buy, size, px, tif, reduce_only, *a, **k):
        self.orders.append({"coin": coin, "size": size, "is_buy": is_buy})
        total = FILLED if len(self.orders) == 1 else size
        return {"status": "ok", "response": {"data": {"statuses": [{"filled": {"totalSz": str(total), "avgPx": str(px),
                                                                                "oid": len(self.orders)}}]}}}


c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"},
                                         "wallets": {W: {"enabled": True, "mode": "ON"}}})
# Ownership is fill-proven from durable copy-account fills (strict rule): record the leader short as copied SELL fills,
# so the owned size covers the release. Without fills the close is unknown-owned and stays parked (stale fixture).
import csv as _csv
c.LIVE_FILLS_CSV.parent.mkdir(parents=True, exist_ok=True)
with open(c.LIVE_FILLS_CSV, "w", newline="", encoding="utf-8") as _fh:
    _w = _csv.DictWriter(_fh, fieldnames=c.LIVE_FILL_FIELDS)
    _w.writeheader()
    _w.writerow({"leader_wallet": W, "coin": COIN, "side": "SELL", "fill_size": 118.6, "source": "TEST_FIXTURE"})
led = c.ManualLedger(path=TMP / "led.json")
g = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
NET = -118.6
led.coin_net = lambda k: NET
led.sleeve = lambda w, k: {"signed_size": NET}
g._manual_sleeves_for_coin = lambda k: [(W, {"signed_size": NET})]
c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {COIN: {"signed_size": NET}}})
c.atomic_write_json(c.ASSET_UNIVERSE_SNAPSHOT_FILE, {"symbols": {COIN: {
    "canonical_coin": COIN, "sdk_coin": COIN, "szDecimals": 4, "price_max_decimals": 5, "tradable_by_sender": True}}})
g._asset_snapshot_loaded = False
g._load_asset_universe_snapshot()
g._ensure_margin_mode = lambda *a, **k: None
g.sender_key_invalid = False
ex = Ex()
g._place_order = ex
g.pending_close.clear_all()
g.pending_close.add(W, COIN, "BUY", PARKED, NOW)

g.release_parked_min_notional_closes(mid_fn=lambda coin: MID, now_ms=NOW)
owed = g.pending_close.balance(W, COIN)
check("PARTIAL_FILL_SETTLES_ONLY_FILLED", abs(owed - (PARKED - FILLED)) < 1e-6, (owed, PARKED - FILLED))

# Now an ORDINARY leader close on the same coin must carry that owed remainder into its wire.
def ordinary_close(size):
    fill = c.LeaderFill("f2", W, COIN, "BUY", MID, size, c.utc_now_ms(), "T")
    return c.Intent("i2", fill, "BUY", size, size * MID, "ON", "fixed", "EXIT_ALLOWED", "EXIT",
                    c.ManualLedger.sleeve_id(W, COIN), "", "SHORT", abs(NET), abs(NET), True, True,
                    c.utc_now_ms(), "lifecycle=EXIT;")

req = 80.0
wire, consumed = g._merge_pending_close(ordinary_close(req), req, 4, MID, {}, {"ok": True, "min_order_value_usd": 10.0})
check("NEXT_CLOSE_MERGES_THE_OWED_REMAINDER", abs(consumed - owed) < 1e-4, (consumed, owed))
check("MERGED_WIRE_INCLUDES_REMAINDER", abs(wire - (req + owed)) < 1e-4, (wire, req + owed))
check("REMAINDER_NOT_DOUBLED", abs(wire - (req + 2 * owed)) > 1e-6, (wire, req + 2 * owed))

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
sys.exit(1 if R.count(False) else 0)
