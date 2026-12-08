"""Exit-recovery remainder (ledger may lag the part-fill): Boss 30 Nov 12:50Z, line 9 (final). The close sends the owned
size, not clamped to the exchange net, not reduce-only; a readable flat net sends nothing. The remainder passed in is already
net of the part that filled, so it is the owned size. Unless the exchange itself requires reduce-only (dust / cannot size).
Owned size without fill evidence is capped at the sleeve (Boss 14:19Z: never close more than we opened).
Run from _archive/hl_stage2: python -u test_close_lag_no_clamp.py   (also runs under pytest)"""
import csv, os, sys, math, tempfile
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import HL_Live_Copy_Service_Core as c

R = []
def check(n, ok, d=""):
    R.append((n, bool(ok))); print(("PASS" if ok else "FAIL"), n, d); print("RESULT::%s_%s" % (n, "PASS" if ok else "FAIL"))

class Ledger:
    def __init__(self, net): self.net = net
    def coin_net(self, k): return self.net

def plan(side, size, led, ex, lag=True, min_ok=None, filled=False):
    me = SimpleNamespace(_sleeve_now=lambda *a: 1.0, owed=SimpleNamespace(clear=lambda *a: None, get=lambda *a: None),
                         _with_owed_drain=lambda *a, **k: a[2], _settle_owed_drain=lambda *a, **k: None, ledger=Ledger(led),
                         cfg=SimpleNamespace(wallet_mode=lambda w: "ON", send_mode_now=lambda: "ON"),
                         _owe_close_excess=lambda *a: None, _sole_sleeve_on_coin=lambda *a: True,
                         _held_resend=lambda *a, **k: 0.0)
    me._reduce_only_on_wire = lambda i, s, exchange_required=False: bool(exchange_required)
    me._fresh_exchange_net = lambda coin: ex
    me._floor_wire_size = lambda s, d: math.floor(s * 10 ** d + 1e-9) / 10 ** d
    intent = SimpleNamespace(fill=SimpleNamespace(leader_wallet="0xabc", coin="RESOLV"), copy_side=side, copy_size=size)
    with tempfile.TemporaryDirectory() as tmp:
        fills_path = Path(tmp) / "live_fills.csv"
        if filled:
            with open(fills_path, "w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=c.LIVE_FILL_FIELDS)
                writer.writeheader()
                writer.writerow({"leader_wallet": "0xabc", "coin": "RESOLV", "side": "BUY",
                                 "fill_size": "10", "source": "copy_account_poll"})
        old_path = c.LIVE_FILLS_CSV
        c.LIVE_FILLS_CSV = fills_path
        try:
            return c.SenderGateway._close_wire_plan(me, intent, size, 2, min_ok, {}, lag)
        finally:
            c.LIVE_FILLS_CSV = old_path

OK = lambda s: True
r = plan("SELL", 10, 10, 4)
check("LAG_CLOSE_ABOVE_NET_SENDS_OWNED_NOT_CLAMPED", r == (False, 1.0, ""), str(r))
r = plan("SELL", 10, 10, 10)
check("LAG_CLOSE_WITHIN_NET_SENDS_OWNED_NOT_REDUCE_ONLY", r == (False, 1.0, ""), str(r))
r = plan("SELL", 10, 10, 4, min_ok=lambda s: False)
check("LAG_CLOSE_NO_TRIM_NOT_REDUCE_ONLY", r == (False, 1.0, ""), str(r))
r = plan("SELL", 10, 10, 0.0)
check("LAG_READABLE_FLAT_SENDS_NOTHING", r[1] == 0.0 and r[0] is False, str(r))
r = plan("SELL", 3, 3, 5)
check("LAG_SMALLER_REMAINDER_SENDS_REMAINDER", r == (False, 1.0, ""), str(r))
r = plan("SELL", 10, 10, 4, filled=True)
check("LAG_CLOSE_ABOVE_NET_SENDS_OWNED_NOT_CLAMPED_FILLED", r == (False, 10.0, ""), str(r))
r = plan("SELL", 12, 12, 4, filled=True)
check("LAG_CLOSE_ABOVE_NET_SENDS_PROVEN_OWNED_NOT_EXCESS_FILLED", r == (False, 10.0, ""), str(r))

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
if __name__ == "__main__":
    raise SystemExit(1 if failed else 0)


def test_recorded_checks_pass():
    # pytest: the checks ran at import; any recorded FAIL is a test failure. Script mode keeps its exit code.
    bad = [n for n, ok in R if not ok]
    assert not bad, "failed checks: %s" % bad
