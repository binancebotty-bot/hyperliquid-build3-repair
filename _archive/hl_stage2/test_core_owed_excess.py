"""Owned close above a readable net. Line 18 (sole sleeve): the whole position closes at the readable net, not reduce-only,
no owed. Boss 30 Nov 12:38Z: a shared coin sends the owned size not reduce-only; a mismatch only alerts. The owed queue is
not written by closes any more. Each case asserts the EXCHANGE net
after the sends and the ledger after the repair. Run from _archive/hl_stage2: HL_LIVE_ENV_FILE=/nonexistent python -u test_core_owed_excess.py"""
import os, sys, tempfile
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import HL_Live_Copy_Service_Core as c

R = []
def check(n, ok, d=""):
    R.append((n, bool(ok))); print(("PASS" if ok else "FAIL"), n, d); print("RESULT::%s_%s" % (n, "PASS" if ok else "FAIL"))

OK = lambda s: True
A = "0x" + "a" * 40          # the leader whose close we are sizing
D = "0x" + "d" * 40          # another leader sharing the coin
c.USER_WALLET = "0x" + "c" * 40
TMP = Path(tempfile.mkdtemp())
_n = [0]

def world(sleeves, net):
    """A real ledger with the given {wallet: signed_size} sleeves on BTC, and an exchange net the test moves."""
    _n[0] += 1
    led = c.ManualLedger(path=TMP / ("l%d.json" % _n[0]))
    for w, size in sleeves.items():
        led.sleeve(w, "BTC")["signed_size"] = size
    led._recompute_net(led.data)
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    gw.owed = c.OwedCloseQueue(TMP / ("owed%d.json" % _n[0]))  # each case has its own owed queue
    st = {"net": net}
    gw._fresh_exchange_net = lambda coin: st["net"]
    return gw, led, st

def it(side, size, wallet=A):
    return SimpleNamespace(fill=SimpleNamespace(leader_wallet=wallet, coin="BTC", leader_fill_id="lf-owed"), leader_fill_id="lf-owed", copy_side=side, copy_size=size,
                           notes="", reason="REDUCE", wallet_position_before=size, intent_id="owed-%s-%s" % (side, size),
                           reduce_only_intended=True)

def send(gw, side, size, wallet=A):
    return gw._close_wire_plan(it(side, size, wallet), size, 2, OK, {}, False)

def ours(led, wallet=A):
    return led.sleeve(wallet, "BTC")["signed_size"]

# 1) sole sleeve, net 10, owned 12: Boss 30 Nov 12:50Z (line 9, final): the owned 12 goes out, not reduce-only, not clamped;
#    the account follows the sleeve and ends at -2. The sleeve fills to 0.
gw, led, st = world({A: 12.0}, 10.0)
r = send(gw, "SELL", 12)
check("SOLE_10_12_SENDS_OWNED_12_NOT_REDUCE_ONLY", r == (False, 12.0, ""), str(r))
st["net"] -= r[1]                                   # the 12 fills on the exchange
check("SOLE_10_12_EXCHANGE_ENDS_AT_MINUS_2", abs(st["net"] - (-2.0)) < 1e-9, str(st["net"]))
led.sleeve(A, "BTC")["signed_size"] = 0.0; led._recompute_net(led.data)   # the fill is matched: our sleeve is flat
check("SOLE_10_12_WRITES_NO_OWED", gw.owed.get(A, "BTC") is None, str(gw.owed.get(A, "BTC")))

# 2) shared coin: ours +12, another leader -2, exchange +10: the owned 12 goes out not reduce-only and nets to -2
gw, led, st = world({A: 12.0, D: -2.0}, 10.0)
r = send(gw, "SELL", 12)
check("SHARED_SENDS_OWNED_SIZE_NOT_REDUCE_ONLY", r == (False, 12.0, ""), str(r))
st["net"] -= r[1]
check("SHARED_EXCHANGE_ENDS_AT_OTHER_LEADER_SLEEVE", abs(st["net"] - (-2.0)) < 1e-9, str(st["net"]))
led.sleeve(A, "BTC")["signed_size"] = 0.0; led._recompute_net(led.data)
check("SHARED_OTHER_LEADER_SLEEVE_UNTOUCHED", abs(led.sleeve(D, "BTC")["signed_size"] + 2.0) < 1e-9)

# 3) sole, net 10, owned 4: unchanged, reduce-only 4
gw, led, st = world({A: 4.0}, 10.0)
r = send(gw, "SELL", 4)
check("SOLE_10_4_SENDS_OWNED_NOT_REDUCE_ONLY", r == (False, 4.0, ""), str(r))

# 4) short mirror, sole: ours -12, net -10, BUY 12 -> the owned 12 goes out, not reduce-only; the account ends at +2
gw, led, st = world({A: -12.0}, -10.0)
r = send(gw, "BUY", 12)
check("SHORT_MIRROR_SOLE_SENDS_OWNED_12_NOT_REDUCE_ONLY", r == (False, 12.0, ""), str(r))
st["net"] += r[1]
check("SHORT_MIRROR_EXCHANGE_ENDS_AT_PLUS_2", abs(st["net"] - 2.0) < 1e-9, str(st["net"]))

# 5) short mirror, shared: ours -12, another leader +2, net -10: BUY 12 goes out as owned size, the exchange ends at +2
gw, led, st = world({A: -12.0, D: 2.0}, -10.0)
r = send(gw, "BUY", 12)
check("SHORT_MIRROR_SHARED_SENDS_OWNED_SIZE", r == (False, 12.0, ""), str(r))
st["net"] += r[1]
check("SHORT_MIRROR_SHARED_EXCHANGE_ENDS_AT_OTHER_SLEEVE", abs(st["net"] - 2.0) < 1e-9, str(st["net"]))

# 6) readable flat net sends nothing, sole or shared
gw, led, st = world({A: 12.0}, 0.0)
r = send(gw, "SELL", 12)
check("READABLE_FLAT_SENDS_NOTHING", r[1] == 0.0 and r[2], str(r))
gw, led, st = world({A: 12.0, D: -2.0}, 0.0)
r = send(gw, "SELL", 12)
check("READABLE_FLAT_SHARED_SENDS_NOTHING", r[1] == 0.0 and r[2], str(r))

# 7) converge residual through the gateway: a sole residual 2 with the exchange flat is held, and the repair clears it
gw, led, st = world({A: 2.0}, 0.0)
r = send(gw, "SELL", 2)
rep = gw._repair_ledger_if_exchange_flat(it("SELL", 2), "converge residual")
check("CONVERGE_RESIDUAL_HELD_THEN_REPAIRED", r[1] == 0.0 and abs(ours(led)) < 1e-9 and bool(rep), f"{r} ledger={ours(led)}")

# 8) shared coin but the LEDGER does not match the EXCHANGE: exchange +10, ledger sum -8 (our 12, other -20).
#    Boss 30 Nov 12:38Z ruling (4): a mismatch only alerts. The owned 12 goes out NOT reduce-only, and the exchange ends at -2.
gw, led, st = world({A: 12.0, D: -20.0}, 10.0)
check("MISMATCH_LEDGER_SUM_NOT_EQUAL_EXCHANGE", abs(led.coin_net("BTC") - 10.0) > 1e-9, str(led.coin_net("BTC")))
r = send(gw, "SELL", 12)
check("MISMATCH_SHARED_SENDS_OWNED_NOT_REDUCE_ONLY", r == (False, 12.0, ""), str(r))
st["net"] -= r[1]
check("MISMATCH_EXCHANGE_ENDS_AT_OWNED_SIZE_SHORT_2", abs(st["net"] - (-2.0)) < 1e-9, str(st["net"]))

# 9) same side, ledger and exchange disagree (coordinator 00:19Z): exchange -2, ledger -8, owned SELL 12. The owned size goes out
#    as the leader sized it (line 9 unchanged; nothing is held), and the mismatch is logged for the operator.
_logged = []
_real_log_error = c.log_error
c.log_error = lambda context, exc: _logged.append((context, str(exc)))
gw, led, st = world({A: 12.0, D: -20.0}, -2.0)
r = send(gw, "SELL", 12)
c.log_error = _real_log_error
check("SAME_SIDE_MISMATCH_SENDS_OWNED_SIZE_AS_SIZED", r == (False, 12.0, ""), str(r))
check("SAME_SIDE_MISMATCH_IS_LOGGED", any(ctx == "close_ledger_exchange_mismatch" for ctx, _m in _logged), str(_logged))

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
if __name__ == "__main__":
    raise SystemExit(1 if failed else 0)


def test_recorded_checks_pass():
    # pytest: the checks ran at import; any recorded FAIL is a test failure. Script mode keeps its exit code.
    bad = [n for n, ok in R if not ok]
    assert not bad, "failed checks: %s" % bad
