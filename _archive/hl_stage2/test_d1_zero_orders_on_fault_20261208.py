"""D1 probe: with an unreadable settings file, are ENTRIES blocked while CLOSES still send?

Rule (checklist line 5 + D1): the named fault is loud, entries place no orders, but a leader CLOSE must still
go — closes are the one thing that is never blocked by config trouble.

This drives the real gate function on both lifecycles with the settings file corrupt, and a recorder in place
of the physical exchange call.
"""
import os, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
TMP = Path(tempfile.mkdtemp(prefix="d1probe_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent",
                   "HL_LIVE_WS_ENABLED": "0", "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
                   "HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64})
import HL_Live_Copy_Service_Core as c

COIN, W = "BTC", "0x" + "a" * 40
R = []


def check(n, ok, d=""):
    R.append(bool(ok))
    print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))


class Ex:
    def __init__(self):
        self.orders = []

    def __call__(self, exchange, coin, is_buy, size, px, tif, reduce_only, *a, **k):
        self.orders.append((coin, is_buy, size))
        return {"status": "ok", "response": {"data": {"statuses": [{"filled": {"oid": "m"}}]}}}


def world(corrupt):
    c.atomic_write_json(c.LIVE_CONFIG_FILE, "{broken" if corrupt else {
        "auto_send_enabled": True, "global_controls": {"send_mode": "ON"},
        "wallets": {W: {"enabled": True, "mode": "ON"}}})
    led = c.ManualLedger(path=TMP / ("l_%s.json" % corrupt))
    g = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    led.coin_net = lambda k: 10.0
    led.sleeve = lambda w, k: {"signed_size": 10.0}
    g._manual_sleeves_for_coin = lambda k: [(W, {"signed_size": 10.0})]
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {COIN: {"signed_size": 10.0}}})
    c.atomic_write_json(c.ASSET_UNIVERSE_SNAPSHOT_FILE, {"symbols": {
        COIN: {"canonical_coin": COIN, "sdk_coin": COIN, "szDecimals": 4, "price_max_decimals": 5,
               "tradable_by_sender": True}}})
    g._asset_snapshot_loaded = False
    g._load_asset_universe_snapshot()
    g._ensure_margin_mode = lambda *a, **k: None
    g.sender_key_invalid = False
    ex = Ex()
    g._place_order = ex
    return g, ex


def intent(side, size, lifecycle):
    fill = c.LeaderFill("f", W, COIN, side, 100.0, size, c.utc_now_ms(), "T")
    reduce = lifecycle in {"EXIT", "REDUCE"}
    return c.Intent("i", fill, side, size, size * 100.0, "ON", "fixed",
                    "EXIT_ALLOWED" if reduce else "ENTRY_ALLOWED", lifecycle,
                    c.ManualLedger.sleeve_id(W, COIN), "", "LONG", size, size, reduce, reduce,
                    c.utc_now_ms(), "lifecycle=%s;" % lifecycle)


def attempt(g, it):
    try:
        ok, status = g.send_if_allowed(it)
        return bool(ok), str(status)
    except Exception as exc:
        return False, "%s: %s" % (type(exc).__name__, str(exc)[:60])


# Control: valid settings -> entry does reach the exchange (fidelity for the zero-count below).
g, ex = world(False)
ok_c, st_c = attempt(g, intent("BUY", 1.0, "ENTRY"))
check("CONTROL_VALID_ENTRY_SENDS", ok_c and len(ex.orders) > 0, (ok_c, st_c, ex.orders))

# Fault: corrupt settings -> entry must not reach the exchange.
g2, ex2 = world(True)
ok_e, st_e = attempt(g2, intent("BUY", 1.0, "ENTRY"))
check("FAULT_ENTRY_PLACES_ZERO_ORDERS", len(ex2.orders) == 0, (st_e, ex2.orders))

# Fault: a leader CLOSE must still send (line 5).
ok_x, st_x = attempt(g2, intent("SELL", 1.0, "EXIT"))
check("FAULT_CLOSE_STILL_SENDS", len(ex2.orders) > 0, (ok_x, st_x, ex2.orders))

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
sys.exit(1 if R.count(False) else 0)
