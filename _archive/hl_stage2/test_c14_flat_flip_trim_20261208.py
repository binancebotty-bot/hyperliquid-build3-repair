#!/usr/bin/env python3
"""C14: leader FLAT closes the whole sleeve, leader FLIP reduces the whole old side then opens, TRIM stays proportional.

Drives the REAL fill->intent builder (LiveCopyCore.build_all), which is the code path a leader fill actually takes
(_close_wire_plan only sizes an intent that has already been built, so testing it directly cannot see flat/flip).
"""
import os, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
TMP = Path(tempfile.mkdtemp(prefix="c14b_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_WS_ENABLED": "0",
                   "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet"})
import HL_Live_Copy_Service_Core as c
# Harness (12-10): ENTRY/ADD sizing needs a FRESH validated follower snapshot stamp (COPY_POLL_STALE blocks sizing).
import json as _json, time as _time
_d = c.load_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {})  # the stamp must name the on-disk snapshot (head d6fbd626)
_sid = str(_d.get("snapshot_id") or "harness-seed") if isinstance(_d, dict) else "harness-seed"
if not (isinstance(_d, dict) and _d.get("snapshot_id")):
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {**(_d if isinstance(_d, dict) else {}), "snapshot_id": _sid})
c.COPY_POLL_STATE_FILE.write_text(_json.dumps({"last_exchange_snapshot_refresh_ms": int(_time.time() * 1000), "last_exchange_snapshot_id": _sid}))

W = "0x" + "a" * 40
COIN = "BTC"
R = []


def check(n, ok, d=""):
    R.append(bool(ok))
    print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))


def core_with(sleeve_signed):
    # Since d7932634 an ENTRY/ADD is blocked (COPY_POLL_STALE) unless the validated snapshot stamp is fresh. A fresh stamp
    # is the normal live condition, so the fixture provides one; the fail-closed guard itself is unchanged.
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"snapshot_id": "c14-snap"})
    c.atomic_write_json(c.COPY_POLL_STATE_FILE, {"last_exchange_snapshot_refresh_ms": c.utc_now_ms(),
                                                 "last_exchange_snapshot_id": "c14-snap"})
    c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"},
                                             "wallets": {W: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 200.0, "norm_base": 200.0}}})
    led = c.ManualLedger(path=TMP / ("l_%s.json" % str(sleeve_signed).replace("-", "m")))
    led.sleeve(W, COIN)["signed_size"] = float(sleeve_signed)
    try:
        led._recompute_net()
    except Exception:
        pass
    return c.IntentBuilder(c.ConfigManager(), led), led


def fill(side, size, start, after=None, px=100.0):
    raw = {"startPosition": start}
    if after is not None:
        raw["leader_position_after"] = after
    return c.LeaderFill("f-" + side + str(size), W, COIN, side, px, size, c.utc_now_ms(), "TEST", raw=raw)


# A. FLAT: follower long 5, leader SELLs 5 from +5 -> 0. Whole sleeve must close.
core, led = core_with(5.0)
ints = core.build_all(fill("SELL", 5.0, "5", 0.0))
total = sum(abs(i.copy_size) for i in ints)
check("A_FLAT_CLOSES_WHOLE_SLEEVE", abs(total - 5.0) < 1e-9, [(i.copy_size, c.classify_send_lifecycle(i)) for i in ints])
check("A_FLAT_LEAVES_NO_DUST", abs(5.0 - total) <= c.POSITION_EPSILON, total)

# A2. FLAT with a rounding residual: leader 5.0 -> 0.0000001 (effectively flat).
core, led = core_with(5.0)
ints2 = core.build_all(fill("SELL", 5.0, "5", 1e-7))
total2 = sum(abs(i.copy_size) for i in ints2)
check("A2_ROUNDING_RESIDUAL_STILL_CLOSES_WHOLE_SLEEVE", abs(total2 - 5.0) < 1e-6, total2)

# B. FLIP: follower long 5, leader SELLs 7 from +5 -> -2. Close 5 then open 2.
core, led = core_with(5.0)
ints3 = core.build_all(fill("SELL", 7.0, "5", -2.0))
sizes = [(round(abs(i.copy_size), 9), c.classify_send_lifecycle(i)) for i in ints3]
close_leg = [s for s, life in sizes if life in {"EXIT", "REDUCE"}]
open_leg = [s for s, life in sizes if life in {"ENTRY", "ADD"}]
check("B_FLIP_HAS_TWO_LEGS", len(ints3) == 2 and close_leg and open_leg, sizes)
check("B_FLIP_CLOSES_WHOLE_OLD_SIDE", close_leg and abs(close_leg[0] - 5.0) < 1e-9, sizes)
check("B_FLIP_OPENS_THE_NEW_SIDE", open_leg and abs(open_leg[0] - 2.0) < 1e-9, sizes)

# C. TRIM: follower long 5, leader SELLs 1 from +5 -> +4. Must stay 1, never 5.
core, led = core_with(5.0)
ints4 = core.build_all(fill("SELL", 1.0, "5", 4.0))
tot4 = sum(abs(i.copy_size) for i in ints4)
check("C_TRIM_STAYS_PROPORTIONAL", abs(tot4 - 1.0) < 1e-9, tot4)
check("C_TRIM_NEVER_CLOSES_WHOLE_SLEEVE", tot4 < 5.0 - 1e-9, tot4)

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
sys.exit(1 if R.count(False) else 0)
