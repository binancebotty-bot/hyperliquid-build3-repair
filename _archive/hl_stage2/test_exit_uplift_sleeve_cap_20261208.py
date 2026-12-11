"""Reviewer probe: does the min-notional EXIT uplift respect the 12-07 SLEEVE CAP?

The branch's own test only ever uses one sleeve, so it cannot show whether an uplift eats another
leader's units on the same coin. This probe builds a two-sleeve book: the account holds both leaders'
short, our sleeve is only part of it, and the close is sub-minimum.

Expected, per the 12-07 ruling: the uplifted close may never exceed OUR sleeve's units, and when the
minimum-notional size would exceed our sleeve the close must stay held (no uplift).
"""
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
tmp = Path(tempfile.mkdtemp(prefix="upliftprobe_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_ENV_FILE": str(tmp / "none.env"), "HL_LIVE_WS_ENABLED": "0",
})
import HL_Live_Copy_Service_Core as c
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from fills_fixture import install_sleeve_owned  # test double: sleeve treated as fill-proven (see fills_fixture.py)
install_sleeve_owned(c)

A = "0x" + "a" * 40
B = "0x" + "b" * 40
c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"},
                                         "wallets": {A: {"enabled": True, "mode": "ON"}, B: {"enabled": True, "mode": "ON"}}})
MIN = c.DEFAULT_MIN_NOTIONAL
R = []


def check(n, ok, d=""):
    R.append(bool(ok))
    print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))


def gateway(coin, account_net, sleeves):
    led = c.ManualLedger(path=tmp / ("led2_%s.json" % coin))
    g = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    led.coin_net = lambda k: account_net
    led.sleeve = lambda w, k, _s=None: {"signed_size": sleeves.get(w, 0.0)}
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {coin: {"signed_size": account_net}}})
    g.pending_close.clear_all()
    return g


def intent(coin, side, size, px, wallet=A):
    fill = c.LeaderFill("f", wallet, coin, side, px, size, c.utc_now_ms(), "T")
    return c.Intent("i", fill, side, size, size * px, "ON", "fixed", "EXIT_ALLOWED", "EXIT",
                    "s", "", "SHORT", 1.0, 1.0, True, True, c.utc_now_ms(), "lifecycle=EXIT;")


PX = 1.0
# Case M1: account short 600, our sleeve 100, other leader 500. Close 0.5 units => $0.50 < $10.
g = gateway("TWO", -600.0, {A: -100.0, B: -500.0})
size = g._exit_min_notional_uplift(intent("TWO", "BUY", 0.5, PX), 0.5, 4, PX, {}, {"ok": True, "min_order_value_usd": MIN})
check("M1_UPLIFT_CAPPED_AT_OUR_SLEEVE", size <= 100.0 + 1e-9, (size, "our sleeve 100 of account 600"))
check("M1_UPLIFT_REACHES_MIN_NOTIONAL", size * PX >= MIN * 0.999, (size, size * PX))
check("M1_DOES_NOT_TOUCH_OTHER_SLEEVE", size <= 100.0 + 1e-9 and size < 500.0, size)

# Case M2: our sleeve only 5 units, other leader 500. The $10 minimum needs 10.1 units => must stay held.
g2 = gateway("SMALL", -505.0, {A: -5.0, B: -500.0})
out2 = g2._exit_min_notional_uplift(intent("SMALL", "BUY", 0.5, PX), 0.5, 4, PX, {}, {"ok": True, "min_order_value_usd": MIN})
check("M2_CANNOT_EAT_OTHER_SLEEVE_TO_REACH_MIN", abs(out2 - 0.5) < 1e-12, (out2, "must stay at raw 0.5, not reach into the 500"))
check("M2_STAYS_HELD_NOT_UPLIFTED", out2 * PX < MIN, (out2, out2 * PX))

# Case M3: control - sole sleeve, uplift should work (the branch's own claim).
g3 = gateway("SOLE", -118.6, {A: -118.6})
out3 = g3._exit_min_notional_uplift(intent("SOLE", "BUY", 83.82043065, 0.10628), 83.82043065, 8, 0.10628, {},
                                    {"ok": True, "min_order_value_usd": MIN})
check("M3_SOLE_SLEEVE_UPLIFT_WORKS", out3 * 0.10628 >= MIN * 0.999 and out3 <= 118.6 + 1e-9, (out3, out3 * 0.10628))

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
sys.exit(1 if R.count(False) else 0)
