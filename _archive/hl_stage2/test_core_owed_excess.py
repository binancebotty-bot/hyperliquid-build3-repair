"""Owed excess of an owned close above a readable net (coordinator 23:48Z): the net part is sent reduce-only, the excess
is never sent, and nothing is left long. Run from _archive/hl_stage2: HL_LIVE_ENV_FILE=/nonexistent python -u test_core_owed_excess.py"""
import os, sys, math
from types import SimpleNamespace
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import HL_Live_Copy_Service_Core as c

R = []
def check(n, ok, d=""):
    R.append((n, bool(ok))); print(("PASS" if ok else "FAIL"), n, d); print("RESULT::%s_%s" % (n, "PASS" if ok else "FAIL"))

OK = lambda s: True

def make(ex_net, owed_log, ledger_data=None):
    me = SimpleNamespace(ledger=SimpleNamespace(coin_net=lambda k: ex_net, data=ledger_data or {}),
                         cfg=SimpleNamespace(wallet_mode=lambda w: "ON", send_mode_now=lambda: "ON"))
    me._reduce_only_for_intent = lambda i: True
    me._fresh_exchange_net = lambda coin: ex_net
    me._floor_wire_size = lambda s, d: math.floor(s * 10 ** d + 1e-9) / 10 ** d
    me._owe_close_excess = lambda intent, ex, net_part, excess: owed_log.append((ex, net_part, excess))
    return me

def intent(side, size, wallet="0xabc"):
    return SimpleNamespace(fill=SimpleNamespace(leader_wallet=wallet, coin="RESOLV"), copy_side=side, copy_size=size,
                           notes="", reason="REDUCE", wallet_position_before=size, intent_id="owed")

def plan(side, size, ex_net, owed_log, ledger_data=None):
    return c.SenderGateway._close_wire_plan(make(ex_net, owed_log, ledger_data), intent(side, size), size, 2, OK, {}, False)

# (1) net 10, owned 12: the capped close sends 10 reduce-only, the account goes flat, the 2 is only ledger over-count
owed = []
sent = plan("SELL", 12, 10, owed)
check("CAP_SENDS_NET_PART_REDUCE_ONLY", sent == (True, 10.0, ""), str(sent))
check("CAP_EXCESS_RECORDED_AS_OWED_NOT_SENT", owed == [(10, 10.0, 2.0)], str(owed))
# once that 10 has filled the exchange is flat: any later close of the 2 is held (nothing to close), never sent long
owed2 = []
after = plan("SELL", 2, 0.0, owed2)
check("AFTER_FILL_FLAT_RESIDUAL_CLOSE_SENDS_NOTHING", after[1] == 0.0 and after[2] and owed2 == [], str(after))

# (2) other leaders share the coin: the plan sizes from the intent only and never writes any other sleeve
ledger = {"by_wallet": {"0xabc": {"RESOLV": {"signed_size": 12.0}}, "0xdef": {"RESOLV": {"signed_size": -2.0}}}}
before = repr(ledger)
owed3 = []
shared = plan("SELL", 12, 10, owed3, ledger_data=ledger)
check("SHARED_COIN_CLOSE_IS_OUR_INTENT_ONLY", shared == (True, 10.0, "") and repr(ledger) == before, str(shared))
check("SHARED_COIN_OTHER_LEADER_SLEEVE_UNCHANGED", ledger["by_wallet"]["0xdef"]["RESOLV"]["signed_size"] == -2.0)

# (3) residual of our own sleeve after the leader is flat: the close path sends the readable net, or nothing when flat.
# converge_once (line 8) queues that residual as an ordinary leader close; the flat-net skip is the case that repairs the
# ledger. Here the residual is 2 and the exchange still holds 2 (the cap did not fill): it closes reduce-only.
owed4 = []
resid = plan("SELL", 2, 2, owed4)
check("RESIDUAL_OWN_SLEEVE_CLOSES_REDUCE_ONLY_WHEN_NET_HOLDS_IT", resid == (True, 2.0, "") and owed4 == [], str(resid))

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
raise SystemExit(1 if failed else 0)
