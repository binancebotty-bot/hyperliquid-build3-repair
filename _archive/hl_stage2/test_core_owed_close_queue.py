"""Owed-close queue (line 8): the owed part of an owned close above the readable net is kept in a persisted queue,
re-sent by the same leader's next close only up to the readable net (never past flat, never past the owed part),
cleared when the account is flat, settled when the drain fills, and alerted once when stuck. Restart-safe.
Run from _archive/hl_stage2: HL_LIVE_ENV_FILE=/nonexistent python -u test_core_owed_close_queue.py"""
import os, sys, tempfile
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import HL_Live_Copy_Service_Core as c

R = []
def check(n, ok, d=""):
    R.append((n, bool(ok))); print(("PASS" if ok else "FAIL"), n, d); print("RESULT::%s_%s" % (n, "PASS" if ok else "FAIL"))

OK = lambda s: True
A = "0x" + "a" * 40
D = "0x" + "d" * 40
c.USER_WALLET = "0x" + "c" * 40
TMP = Path(tempfile.mkdtemp())
_n = [0]

# ---- the queue on its own: persisted, settled, deduped, side-checked, alerted once ----
p = TMP / "owed_q.json"
q = c.OwedCloseQueue(p)
q.add(A, "BTC", "SELL", 2.0, "i1", 0)
q2 = c.OwedCloseQueue(p)   # a restart: a new process loads the same file
check("QUEUE_PERSISTS_ACROSS_RESTART", q2.get(A, "BTC") is not None and abs(q2.get(A, "BTC")["owed"] - 2.0) < 1e-9)
check("ADD_SAME_INTENT_IS_NOT_DOUBLED", q2.add(A, "BTC", "SELL", 2.0, "i1", 0) is False and abs(q2.get(A, "BTC")["owed"] - 2.0) < 1e-9)
q2.settle(A, "BTC", 1.5)
check("SETTLE_REDUCES_OWED", abs(q2.get(A, "BTC")["owed"] - 0.5) < 1e-9)
q2.settle(A, "BTC", 0.5)
check("SETTLE_TO_ZERO_CLEARS_ENTRY", q2.get(A, "BTC") is None)
q2.add(A, "BTC", "SELL", 1.0, "i2", 0)
try:
    q2.add(A, "BTC", "BUY", 1.0, "i3", 0)
    opposite_refused = False
except ValueError:
    opposite_refused = True
check("OPPOSITE_SIDE_IS_REFUSED", opposite_refused)
stuck1 = q2.stuck(10 ** 12)
stuck2 = q2.stuck(10 ** 12)
check("STUCK_ALERT_FIRES_ONCE", len(stuck1) == 1 and stuck2 == [], "%d then %d" % (len(stuck1), len(stuck2)))

# ---- the engine: excess is queued; a later close re-sends it up to the readable net; flat clears it ----
def world(sleeves, net):
    _n[0] += 1
    led = c.ManualLedger(path=TMP / ("l%d.json" % _n[0]))
    for w, size in sleeves.items():
        led.sleeve(w, "BTC")["signed_size"] = size
    led._recompute_net(led.data)
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    gw.owed = c.OwedCloseQueue(TMP / ("owed%d.json" % _n[0]))
    st = {"net": net}
    gw._fresh_exchange_net = lambda coin: st["net"]
    return gw, led, st

def apply_owned_fill(gw, led, wallet=A):
    """The owned close filled: our ledger sleeve moves to the position the owed part was recorded against."""
    e = gw.owed.get(wallet, "BTC")
    if e and e.get("sleeve_after") is not None:
        led.sleeve(wallet, "BTC")["signed_size"] = e["sleeve_after"]; led._recompute_net(led.data)

def it(side, size, wallet=A, iid="x"):
    return SimpleNamespace(fill=SimpleNamespace(leader_wallet=wallet, coin="BTC", leader_fill_id="lf-" + iid), leader_fill_id="lf-" + iid,
                           copy_side=side, copy_size=size, notes="", reason="REDUCE", wallet_position_before=size,
                           intent_id="owedq-" + iid, reduce_only_intended=True)

# sole sleeve 12, readable net 10: the first close sends 10 reduce-only and queues the owed 2
gw, led, st = world({A: 14.0}, 10.0)
r1 = gw._close_wire_plan(it("SELL", 12, iid="a"), 12, 2, OK, {}, False)
apply_owned_fill(gw, led)
check("FIRST_CLOSE_SENDS_NET_PART_REDUCE_ONLY", r1 == (True, 10.0, ""), str(r1))
check("EXCESS_IS_QUEUED", gw.owed.get(A, "BTC") is not None and abs(gw.owed.get(A, "BTC")["owed"] - 2.0) < 1e-9,
      str(gw.owed.get(A, "BTC")))

# the leader's next close (3) arrives while the readable net is still 10: the owed 2 is re-sent with it, never past 10
t = {}
r2 = gw._close_wire_plan(it("SELL", 3, iid="b"), 3, 2, OK, t, False)
check("NEXT_CLOSE_RESENDS_OWED_UP_TO_NET", r2 == (True, 5.0, "") and abs(t.get("owed_drain", 0) - 2.0) < 1e-9, str(r2) + " " + str(t))
check("OWED_STAYS_UNTIL_SETTLED", abs(gw.owed.get(A, "BTC")["owed"] - 2.0) < 1e-9)
gw._settle_owed_drain(it("SELL", 3, iid="b"), t, 2.0)
check("SETTLED_DRAIN_CLEARS_OWED", gw.owed.get(A, "BTC") is None)

# never past the readable net: owed 2, the next close 9, net 10 -> 10 total (drain 1), reduce-only
gw, led, st = world({A: 14.0}, 10.0)
gw._close_wire_plan(it("SELL", 12, iid="c"), 12, 2, OK, {}, False)
apply_owned_fill(gw, led)
t = {}
r3 = gw._close_wire_plan(it("SELL", 9, iid="d"), 9, 2, OK, t, False)
check("DRAIN_NEVER_PASSES_READABLE_NET", r3 == (True, 10.0, "") and abs(t.get("owed_drain", 0) - 1.0) < 1e-9, str(r3) + " " + str(t))

# the account goes flat: the owed part is moot and is cleared
st["net"] = 0.0
r4 = gw._close_wire_plan(it("SELL", 3, iid="e"), 3, 2, OK, {}, False)
check("FLAT_CLEARS_OWED", gw.owed.get(A, "BTC") is None and r4[0] is False, str(r4))

# restart: the owed excess survives a new gateway on the same queue file, and a later close drains it
gw, led, st = world({A: 14.0}, 10.0)
path = gw.owed.path
gw._close_wire_plan(it("SELL", 12, iid="f"), 12, 2, OK, {}, False)
apply_owned_fill(gw, led)
gw2 = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
gw2.owed = c.OwedCloseQueue(path)
gw2._fresh_exchange_net = lambda coin: st["net"]
t = {}
r5 = gw2._close_wire_plan(it("SELL", 3, iid="g"), 3, 2, OK, t, False)
check("RESTART_KEEPS_AND_DRAINS_OWED", r5 == (True, 5.0, "") and abs(t.get("owed_drain", 0) - 2.0) < 1e-9, str(r5) + " " + str(t))

# ---- review 7963d2a6: stale owed is not drained on a reopened position; sleeve flat clears; settle by filled only ----
gw, led, st = world({A: 14.0}, 10.0)
gw._close_wire_plan(it("SELL", 12, iid="h"), 12, 2, OK, {}, False)           # owed 2 queued against this position
led.sleeve(A, "BTC")["signed_size"] = 10.0; led._recompute_net(led.data)    # the account went flat and the leader reopened: our sleeve is 10 again
st["net"] = 10.0
r6 = gw._close_wire_plan(it("SELL", 5, iid="i"), 5, 2, OK, {}, False)
check("STALE_OWED_IS_NOT_DRAINED_ON_REOPENED_POSITION", r6 == (True, 5.0, ""), str(r6))

gw, led, st = world({A: 14.0}, 10.0)
gw._close_wire_plan(it("SELL", 12, iid="j"), 12, 2, OK, {}, False)
led.sleeve(A, "BTC")["signed_size"] = 0.0; led._recompute_net(led.data)     # our sleeve is flat: the owed part is moot
gw._close_wire_plan(it("SELL", 3, iid="k"), 3, 2, OK, {}, False)
check("FLAT_SLEEVE_CLEARS_OWED", gw.owed.get(A, "BTC") is None)

gw, led, st = world({A: 14.0}, 10.0)
gw._close_wire_plan(it("SELL", 12, iid="l"), 12, 2, OK, {}, False)
apply_owned_fill(gw, led)
t = {}
r7 = gw._close_wire_plan(it("SELL", 3, iid="m"), 3, 2, OK, t, False)
gw._settle_owed_drain(it("SELL", 3, iid="m"), t, 1.0)                          # only 1 of the 2 drained filled
check("SETTLE_BY_FILLED_ONLY_LEAVES_UNFILLED_OWED", gw.owed.get(A, "BTC") is not None and abs(gw.owed.get(A, "BTC")["owed"] - 1.0) < 1e-9,
      str(gw.owed.get(A, "BTC")))

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
raise SystemExit(1 if failed else 0)
