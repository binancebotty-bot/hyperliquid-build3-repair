"""B4-I22 (reduction close not trapped by block/allow lists) and PRICE-005 (reduction never trapped by entry protection).
Behaviour test of SenderGateway/engine _decision for EXIT/REDUCE vs ENTRY/ADD. Run from _archive/hl_stage2:
  HL_LIVE_ENV_FILE=/nonexistent python3 -I test_close_rows_b4i22_price005_20261208.py"""
import os, sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("HL_LIVE_ENV_FILE", "/nonexistent")
import HL_Live_Copy_Service_Core as c

W = "0x" + "b" * 40

def make(allowed=False, liquid=False, min_notional=10.0):
    cfg = SimpleNamespace(
        wallet_enabled=lambda w: True,
        wallet_mode=lambda w: "ON",
        is_symbol_allowed=lambda coin: (allowed, "blocked by test list"),
        liquidity_block=lambda coin: (liquid, "illiquid by test"),
        min_notional=lambda: min_notional,
    )
    me = SimpleNamespace(cfg=cfg, _sizing_block={}, _is_leader_close_fill=lambda fill: False)
    return me

def fill(coin="BTC"):
    return c.LeaderFill("f", W, coin, "SELL", 100.0, 1.0, 1, "T")

def decide(me, lifecycle, notional, before=1.0):
    return c.Engine._decision(me, W, fill(), lifecycle, notional, before) if hasattr(c, "Engine") else None

# The method lives on the engine class; find its owner
OWNER = None
for name in dir(c):
    obj = getattr(c, name)
    if isinstance(obj, type) and hasattr(obj, "_decision"):
        OWNER = obj
        break

def run(me, lifecycle, notional):
    return OWNER._decision(me, W, fill(), lifecycle, notional, 1.0)

def main():
    fails = 0
    def rec(row, ok, detail=""):
        nonlocal fails
        if not ok: fails += 1
        print(f"RESULT::{row}_{'PASS' if ok else 'FAIL'} {detail}")
    # B4-I22: symbol not allowed and illiquid: a REDUCE/EXIT must still be allowed.
    me = make(allowed=False, liquid=False)
    d_exit = run(me, "EXIT", 5.0)
    d_red = run(me, "REDUCE", 5.0)
    rec("B4_I22_EXIT_NOT_TRAPPED", d_exit[0] == "EXIT_ALLOWED", str(d_exit))
    rec("B4_I22_REDUCE_NOT_TRAPPED", d_red[0] == "EXIT_ALLOWED", str(d_red))
    # control: the same block must still stop an entry (proves the test is not vacuous)
    d_entry = run(me, "ENTRY", 50.0)
    rec("B4_I22_ENTRY_STILL_BLOCKED", d_entry[0] == "SYMBOL_UNAVAILABLE", str(d_entry))
    # PRICE-005: a reduction with copy_notional below min_notional is not trapped by the entry notional gate
    me2 = make(allowed=True, liquid=True, min_notional=10.0)
    d_small = run(me2, "REDUCE", 0.5)
    rec("PRICE_005_SMALL_REDUCTION_NOT_TRAPPED", d_small[0] == "EXIT_ALLOWED", str(d_small))
    d_small_entry = run(me2, "ENTRY", 0.5)
    rec("PRICE_005_CONTROL_SMALL_ENTRY_BLOCKED", d_small_entry[0] == "BELOW_MIN_NOTIONAL", str(d_small_entry))
    print(f"TOTAL=6 FAILED={fails}")
    return 0 if fails == 0 else 1

if __name__ == "__main__":
    sys.exit(main())
