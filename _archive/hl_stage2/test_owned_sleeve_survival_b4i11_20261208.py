"""B4-I11 OWNED_SLEEVE_SURVIVAL: an owned sleeve written by a fill must survive a restart (new ManualLedger on the same
file reads the same signed size). Run from _archive/hl_stage2: HL_LIVE_ENV_FILE=/nonexistent python3 -I <this file>"""
import os, sys, tempfile
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("HL_LIVE_ENV_FILE", "/nonexistent")
import HL_Live_Copy_Service_Core as c

W = "0x" + "c" * 40
tmp = Path(tempfile.mkdtemp(prefix="b4i11_")) / "manual_live_positions.json"

def intent(side, size):
    fill = c.LeaderFill("lf-" + side, W, "BTC", side, 100.0, size, 1, "T")
    return SimpleNamespace(fill=fill, copy_side=side, copy_size=size, intent_id="int-" + side, copy_notional=size * 100.0,
                           position_id="pos-b4i11", sleeve_id=f"{W}|BTC", position_direction_before="LONG",
                           wallet_position_before=0.0, coin_net_before=0.0, lifecycle="ENTRY")

def main():
    fails = 0
    led = c.ManualLedger(path=tmp)
    led.apply_copy_fill(intent("BUY", 2.0), {"side": "BUY", "size": 2.0, "price": 100.0, "copy_fill_id": "cf-1"})
    led.save()
    before = led.wallet_coin_position(W, "BTC")
    again = c.ManualLedger(path=tmp)
    after = again.wallet_coin_position(W, "BTC")
    ok = abs(before - 2.0) < 1e-9 and abs(after - before) < 1e-9
    fails += 0 if ok else 1
    print(f"RESULT::B4_I11_SLEEVE_SURVIVES_RESTART_{'PASS' if ok else 'FAIL'} before={before} after={after}")
    print(f"TOTAL=1 FAILED={fails}")
    return 0 if not fails else 1

if __name__ == "__main__":
    sys.exit(main())
