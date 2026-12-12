#!/usr/bin/env python3
"""D1 closes-only degraded start: unreadable settings must not stop the engine.

Ruling: on an unparseable config the engine STARTS, blocks entries, still sends closes, raises a visible
SETTINGS_UNREADABLE row, and resumes entries once the file reads clean. An explicit operator OFF still blocks.
"""
import os, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
TMP = Path(tempfile.mkdtemp(prefix="d1deg_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_WS_ENABLED": "0",
                   "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_LIQ_PARITY": "0",
                   "HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64})
import sys as _iso_sys, os as _iso_os
_iso_sys.path.insert(0, _iso_os.path.dirname(_iso_os.path.abspath(__file__)))
import _test_isolation  # noqa: F401  (test data and network isolation)
import HL_Live_Copy_Service_Core as c

W, COIN = "0x" + "a" * 40, "BTC"
R = []


def check(n, ok, d=""):
    R.append(bool(ok))
    print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))


class Ex:
    def __init__(self):
        self.orders = []

    def __call__(self, exchange, coin, is_buy, size, px, tif, reduce_only, *a, **k):
        self.orders.append((coin, is_buy, size))
        return {"status": "ok", "response": {"data": {"statuses": [{"filled": {"oid": "m", "totalSz": str(size)}}]}}}


# Local SDK doubles and a fixed follower mid: the order call is the recorder, and nothing reaches a live host.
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
c.follower_mid = lambda coin: 100.0


def _fixed_mid_snapshot(coin):
    fetched_ms = c.utc_now_ms()
    return c.follower_mid(coin), (fetched_ms, fetched_ms + int(c.fnum(os.getenv("HL_LIVE_MIDS_MAX_AGE_SEC"), 5.0) * 1000))

c.follower_mid_snapshot = _fixed_mid_snapshot


def world(corrupt=True, send_mode="ON"):
    if corrupt:
        c.LIVE_CONFIG_FILE.write_text("{broken", encoding="utf-8")
    else:
        c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True,
                                                 "global_controls": {"send_mode": send_mode},
                                                 "wallets": {W: {"enabled": True, "mode": "ON"}}})
    led = c.ManualLedger(path=TMP / ("l_%s_%s.json" % (corrupt, send_mode)))
    g = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    led.coin_net = lambda k: 10.0
    led.sleeve = lambda w, k: {"signed_size": 10.0}
    g._manual_sleeves_for_coin = lambda k: [(W, {"signed_size": 10.0})]
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {COIN: {"signed_size": 10.0}}})
    c.atomic_write_json(c.ASSET_UNIVERSE_SNAPSHOT_FILE, {"symbols": {COIN: {
        "canonical_coin": COIN, "sdk_coin": COIN, "szDecimals": 4, "price_max_decimals": 5, "tradable_by_sender": True}}})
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


# A. Engine BUILDS on an unparseable config and reports degraded.
g, ex = world(corrupt=True)
check("A_ENGINE_STARTS_DEGRADED", bool(g.cfg.settings_fault), repr(getattr(g.cfg, "settings_fault", None))[:80])

# B. Entries place zero orders and say why.
ok_b, st_b = g.send_if_allowed(intent("BUY", 1.0, "ENTRY"))
check("B_ENTRY_BLOCKED_NAMED", ok_b is False and st_b == "ENTRY_BLOCKED_SETTINGS_UNREADABLE" and len(ex.orders) == 0,
      (ok_b, st_b, ex.orders))

# C. Closes still send.
ok_c, st_c = g.send_if_allowed(intent("SELL", 1.0, "EXIT"))
check("C_CLOSE_STILL_SENDS", len(ex.orders) == 1, (ok_c, st_c, ex.orders))

# D. A visible SETTINGS_UNREADABLE row exists.
rows = c.read_csv_rows(c.RECONCILIATION_CSV) if hasattr(c, "read_csv_rows") else []
named = [r for r in rows if "SETTINGS_UNREADABLE" in str(r.get("event") or "") or "SETTINGS_UNREADABLE" in str(r.get("terminal_state") or "")]
check("D_RED_ROW_RAISED", len(named) >= 1, len(named))
acts = {str(r.get("action") or "") for r in named}
check("D_CLOSE_ROW_ACTION", "CLOSE_ALLOWED_DESPITE_SETTINGS_FAULT" in acts, acts)

# E. Recovery: fix the file, entries resume by themselves.
c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"},
                                         "wallets": {W: {"enabled": True, "mode": "ON"}}})
g._manual_sleeves_for_coin = lambda k: [(W, {"signed_size": 10.0})]
ok_e, st_e = g.send_if_allowed(intent("BUY", 1.0, "ENTRY"))
check("E_ENTRIES_RESUME_AFTER_FIX", ok_e is True and len(ex.orders) == 2, (ok_e, st_e, ex.orders))

# F. Explicit operator OFF still blocks a close (the guard against an over-permissive bypass).
g2, ex2 = world(corrupt=False, send_mode="OFF")
ok_f, st_f = g2.send_if_allowed(intent("SELL", 1.0, "EXIT"))
check("F_OPERATOR_OFF_STILL_BLOCKS_CLOSE", ok_f is False and st_f == "MASTER_REAL_ORDERS_OFF" and len(ex2.orders) == 0,
      (ok_f, st_f, ex2.orders))

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
sys.exit(1 if R.count(False) else 0)
