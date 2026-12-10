#!/usr/bin/env python3
"""EXIT min-notional uplift (red-first, 8 Dec 2026).

Incident: follower shorts ARB -118.6, ADA -98.0, ONDO -53.0, POL -196.0 (testnet) were each left open. The leader
closed 70.7% / 43.3% / 33.6% / 39.0% of its shorts (real fills). Each follower partial close was below the $10 minimum
notional, so it was parked in the pending-close balance (PENDING_CLOSE_DEFERRED) and nothing ever released it: the
balance only merges into a LATER leader close, and the leader's close was final. Nothing was sent.

Rule under test: a reduce-only EXIT/REDUCE close below the minimum notional is rounded UP to the minimum (reduce-only,
so it can never open exposure), capped at the follower's own position and sleeve, and only when the over-close is
within HL_LIVE_EXIT_UPLIFT_MAX_ABS_USD. Otherwise the existing hold is kept.

Run: HL_LIVE_ENV_FILE=/nonexistent python test_exit_min_notional_uplift.py
"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
tmp = Path(tempfile.mkdtemp(prefix="exit_uplift_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LEADER_NETWORK": "testnet",
                   "HL_FOLLOWER_NETWORK": "testnet"})
os.environ.pop("HL_LIVE_EXIT_UPLIFT_MAX_ABS_USD", None)
import HL_Live_Copy_Service_Core as c
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from fills_fixture import install_sleeve_owned  # test double: sleeve treated as fill-proven (see fills_fixture.py)
install_sleeve_owned(c)
R = []
def check(n, ok, d=""):
    R.append(bool(ok)); print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))
A = "0x" + "a" * 40
c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"}, "wallets": {A: {"enabled": True, "mode": "ON"}}})
MIN = c.DEFAULT_MIN_NOTIONAL

def setup(coin, exchange_net, sleeve=None):
    led = c.ManualLedger(path=tmp / ("led_%s.json" % coin))
    g = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    led.coin_net = lambda k: exchange_net
    sl = exchange_net if sleeve is None else sleeve
    led.sleeve = lambda w, k, _s=sl: {"signed_size": _s}
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {coin: {"signed_size": exchange_net}}})
    g.pending_close.clear_all()
    return g

def intent(coin, lifecycle, side, size, px):
    fill = c.LeaderFill("f", A, coin, side, px, size, c.utc_now_ms(), "T")
    reduce = lifecycle in {"EXIT", "REDUCE"}
    return c.Intent("i", fill, side, size, size * px, "ON", "fixed", "EXIT_ALLOWED" if reduce else "ENTRY_ALLOWED", lifecycle,
                    "s", "", "SHORT", 1.0, 1.0, reduce, reduce, c.utc_now_ms(), "lifecycle=%s;" % lifecycle)

def resolved_for(coin):
    return {"ok": True, "sdk_coin": coin, "raw_coin": coin, "min_order_value_usd": MIN}

# Incident row: ARB. Follower short -118.6 (sleeve -118.6), leader BUY-to-close 83.82 at 0.10628 (notional ~8.9 < 10).
ARB_PX, ARB_POS, ARB_CLOSE = 0.10628, 118.6, 83.82043065
g = setup("ARB", -ARB_POS)
it = intent("ARB", "EXIT", "BUY", ARB_CLOSE, ARB_PX)
check("ARB_PRECONDITION_BELOW_MIN", ARB_CLOSE * ARB_PX < MIN, (ARB_CLOSE * ARB_PX, MIN))
ok0, info0 = g._validate_final_wire_order(it, resolved_for("ARB"), "ARB", ARB_CLOSE, ARB_PX, {})
check("ARB_RAW_CLOSE_STILL_HELD_BY_GATE_B", ok0 is False and str(info0.get("terminal_state")) == "PENDING_CLOSE_DEFERRED", (ok0, info0.get("terminal_state")))

timing = {}
size = g._exit_min_notional_uplift(it, ARB_CLOSE, None, ARB_PX, timing, resolved_for("ARB"))
check("ARB_UPLIFTED_TO_MIN_NOTIONAL", size * ARB_PX >= MIN, (size, size * ARB_PX))
check("ARB_UPLIFT_NEVER_EXCEEDS_POSITION", size <= ARB_POS + 1e-9, (size, ARB_POS))
check("ARB_UPLIFT_MARKED_IN_TIMING", "exit_min_notional_uplift" in timing, timing)
ok1, info1 = g._validate_final_wire_order(it, resolved_for("ARB"), "ARB", size, ARB_PX, {})
check("ARB_UPLIFTED_CLOSE_PASSES_FINAL_GATE", ok1 is True, (ok1, info1.get("terminal_state")))

# Over-close guard: a whole-position-sized uplift that would exceed the configured over-close cap is NOT sent (held).
os.environ["HL_LIVE_EXIT_UPLIFT_MAX_ABS_USD"] = "0.5"
timing2 = {}
held = g._exit_min_notional_uplift(it, ARB_CLOSE, None, ARB_PX, timing2, resolved_for("ARB"))
check("OVERCLOSE_CAP_KEEPS_HOLD", abs(held - ARB_CLOSE) < 1e-12 and "exit_min_notional_uplift" not in timing2, (held, timing2))
os.environ.pop("HL_LIVE_EXIT_UPLIFT_MAX_ABS_USD", None)

# Never opens: a close from a flat sleeve or flat account is not uplifted.
g2 = setup("ADA", 0.0)
it2 = intent("ADA", "EXIT", "BUY", 42.46521932, 0.12958)
s2 = g2._exit_min_notional_uplift(it2, 42.46521932, None, 0.12958, {}, resolved_for("ADA"))
check("FLAT_ACCOUNT_NOT_UPLIFTED", abs(s2 - 42.46521932) < 1e-12, s2)

# Entry/add are never uplifted by this rule (their existing rule and DUST_BELOW_MIN_NOTIONAL are unchanged).
g3 = setup("POL", -196.0)
it3 = intent("POL", "ENTRY", "SELL", 76.4958124, 0.060888)
s3 = g3._exit_min_notional_uplift(it3, 76.4958124, None, 0.060888, {}, resolved_for("POL"))
check("ENTRY_NOT_UPLIFTED_BY_EXIT_RULE", abs(s3 - 76.4958124) < 1e-12, s3)

# POL incident row: short -196, close 76.50 at 0.060888; uplift must be within position.
g4 = setup("POL", -196.0)
it4 = intent("POL", "EXIT", "BUY", 76.4958124, 0.060888)
s4 = g4._exit_min_notional_uplift(it4, 76.4958124, None, 0.060888, {}, resolved_for("POL"))
check("POL_UPLIFTED_TO_MIN_WITHIN_POSITION", s4 * 0.060888 >= MIN and s4 <= 196.0 + 1e-9, (s4, s4 * 0.060888))


# Sleeve cap (12-07 ruling): another leader holds the rest of the coin. Our sleeve is only 50; the uplift to ~94 ARB would
# eat the other leader's units, so it must NOT be uplifted (held / combined instead).
g5 = setup("ARB", -200.0, sleeve=-50.0)
it5 = intent("ARB", "EXIT", "BUY", 30.0, ARB_PX)
s5 = g5._exit_min_notional_uplift(it5, 30.0, None, ARB_PX, {}, resolved_for("ARB"))
check("SHARED_COIN_UPLIFT_NEVER_EXCEEDS_OWN_SLEEVE", abs(s5 - 30.0) < 1e-12 and s5 <= 50.0, s5)

# Whole-sleeve case: our sleeve IS the entire position -> the uplift may close up to the sleeve (never beyond).
g6 = setup("ARB", -ARB_POS, sleeve=-ARB_POS)
it6 = intent("ARB", "EXIT", "BUY", ARB_CLOSE, ARB_PX)
s6 = g6._exit_min_notional_uplift(it6, ARB_CLOSE, None, ARB_PX, {}, resolved_for("ARB"))
check("WHOLE_SLEEVE_UPLIFT_WITHIN_SLEEVE", s6 * ARB_PX >= MIN and s6 <= ARB_POS + 1e-9, s6)

print("SUMMARY %d/%d" % (sum(R), len(R)))
sys.exit(0 if all(R) else 1)
