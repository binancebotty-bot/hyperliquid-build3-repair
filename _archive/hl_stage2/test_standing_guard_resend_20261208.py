"""SG-RESEND-01 (coordinator ruling 10:56Z): cancelling an aged reduce-only standing close by the guard is allowed
ONLY if the owed quantity is re-sent at once. Expected: the owed queue receives the cancelled quantity.
Run from _archive/hl_stage2: HL_LIVE_ENV_FILE=/nonexistent python3 -I test_standing_guard_resend_20261208.py"""
import os, sys, threading
from types import SimpleNamespace
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("HL_LIVE_ENV_FILE", "/nonexistent")
import HL_Live_Copy_Service_Core as c

class Ledger:
    def __init__(self, sleeve, led_net): self.sleeve_qty, self.led_net = sleeve, led_net
    def wallet_coin_position(self, w, k): return self.sleeve_qty
    def coin_net(self, k): return self.led_net
    def sleeve(self, w, k): return {"signed_size": self.sleeve_qty}

class Audit:
    def __init__(self): self.rows = []
    def append_reconciliation(self, *a, **k): self.rows.append((a, k))

class Owed:
    def __init__(self): self.added = []
    def add(self, wallet, coin, side, amount, intent_id, now_ms, *a, **k):
        self.added.append((wallet, coin, side, amount, intent_id)); return True

ROW = {"oid": "7", "coin": "BTC", "sdk_coin": "BTC", "size": 10.0, "side": "SELL", "intent_id": "i1",
       "reduce_only": True, "sleeve_signed": 10.0, "wallet": "0xw", "led_net": 10.0, "sleeve_tol": 0.0}

def run(ex_net):
    owed = Owed()
    me = SimpleNamespace(_resting_lock=threading.RLock(), _standing_closes={"s1": dict(ROW, placed_ms=c.utc_now_ms() - 10**9)},
                         ledger=Ledger(10.0, 10.0), audit=Audit(), owed=owed, _standing_guard_ms=0,
                         cfg=SimpleNamespace(send_mode_now=lambda: "ON", master_switch_now=lambda: True))
    me.truth_refresh = None
    me._standing_filled_size = lambda oid, size: 0.0
    me._owned_fill_size = lambda oid: 0.0
    me._floor_wire_size = lambda size, dec: size
    me._send_real = lambda *a, **k: (True, "FILLED", {"exchange_called": True})
    me._fresh_exchange_net = lambda coin: ex_net
    me._exchange_client_for_coin = lambda coin: (object(), "BTC")
    me._cancel_order = lambda ex, sdk, oid: {"response": {"data": {"statuses": ["success"]}}}
    n = c.SenderGateway.guard_standing_closes(me)
    return n, owed.added

def main():
    n, added = run(ex_net=10.0)
    ok_cancel = n == 1
    ok_resend = any(a[1] == "BTC" and abs(a[3] - 10.0) < 1e-9 for a in added)
    print(f"SG_RESEND_01_CANCEL {'PASS' if ok_cancel else 'FAIL'} cancelled={n}")
    print(f"RESULT::SG_RESEND_01_{'PASS' if ok_resend else 'FAIL'} owed_added={added}")
    return 0 if (ok_cancel and ok_resend) else 1

if __name__ == "__main__":
    sys.exit(main())
