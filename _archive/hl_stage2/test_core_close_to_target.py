"""Closes send the fill-proven owned size, independent of aggregate exchange net (Boss 18 Nov 13:10Z, ops/BOSS_RULES_CHECKLIST.md
line 9). Boss 30 Nov 12:38Z: a close may cross zero, is NOT reduce-only, and writes no owed queue; dust and switch-off stay reduce-only. Run (from _archive/hl_stage2): HL_LIVE_ENV_FILE=/nonexistent python -u test_core_close_to_target.py"""
import os, sys, math
from types import SimpleNamespace
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import HL_Live_Copy_Service_Core as c

R = []
def check(n, ok, d=""):
    R.append((n, bool(ok))); print(("PASS" if ok else "FAIL"), n, d); print("RESULT::%s_%s" % (n, "PASS" if ok else "FAIL"))

class Ledger:
    def __init__(self, net): self.net = net
    def coin_net(self, k): return self.net

OWED = []

def plan(side, size, led, ex, mode="ON", dust=False, readable=True, fresh=None, lifecycle_exit=True, sz_dec=2, min_ok=None, env=None, lag=False, gmode="ON", clear_calls=None):
    snap = ({"RESOLV": ex}, "") if readable else ({}, "exchange snapshot unavailable")
    me = SimpleNamespace(_alert_close_nothing_held=lambda *a, **k: None, _sleeve_now=lambda *a: abs(size), owed=SimpleNamespace(clear=lambda *a: clear_calls.append(a) if clear_calls is not None else None, get=lambda *a: None), _with_owed_drain=lambda *a, **k: a[2], _held_resend=lambda *a, **k: 0.0, _settle_owed_drain=lambda *a, **k: None, ledger=Ledger(led), cfg=SimpleNamespace(wallet_mode=lambda w: mode, send_mode_now=lambda: gmode))
    me._fill_proven_owned = lambda *a: abs(size)
    me._is_close_intent = lambda i: lifecycle_exit
    me._persisted_exchange_positions = lambda: snap
    me._fresh_exchange_net = lambda coin: (ex if readable else None)
    me._floor_wire_size = lambda s, d: math.floor(s * 10 ** d + 1e-9) / 10 ** d
    me._owe_close_excess = lambda intent, ex, net_part, excess: OWED.append((ex, net_part, excess))
    me._sole_sleeve_on_coin = lambda intent: True   # these cases are the sole sleeve on the coin (line 18)
    intent = SimpleNamespace(fill=SimpleNamespace(leader_wallet="0xabc", coin="RESOLV"), copy_side=side, copy_size=size)
    timing = {"dust_close_below_min_notional": "x"} if dust else {}
    old = os.environ.get("HL_LIVE_CLOSE_TO_TARGET")
    if env is not None: os.environ["HL_LIVE_CLOSE_TO_TARGET"] = env
    old_fill_proven_owned = c.SenderGateway._fill_proven_owned
    if lag:
        c.SenderGateway._fill_proven_owned = lambda self, i: abs(size)
    try:
        return c.SenderGateway._close_wire_plan(me, intent, size, sz_dec, min_ok, timing, lag)
    finally:
        c.SenderGateway._fill_proven_owned = old_fill_proven_owned
        if env is not None:
            if old is None: os.environ.pop("HL_LIVE_CLOSE_TO_TARGET")
            else: os.environ["HL_LIVE_CLOSE_TO_TARGET"] = old

OK = lambda s: True
check("AGREEING_CLOSE_NOT_REDUCE_ONLY", plan("SELL", 10, 10, 10, min_ok=OK) == (False, 10.0, ""))
check("CLOSE_ABOVE_NET_SENDS_OWNED_NOT_REDUCE_ONLY", plan("SELL", 10, 5, 5, min_ok=OK) == (False, 10.0, ""))  # edge of line 9 (23:46Z)  # other sleeves net: goes net short 5
check("ABOVE_NET_SENDS_OWNED_NOT_REDUCE_ONLY", plan("SELL", 10, 10, 4, min_ok=OK) == (False, 10.0, ""))  # edge of line 9 (23:46Z)
r = plan("SELL", 10, 10, 0.0, min_ok=OK)
check("EXCHANGE_FLAT_SENDS_OWNED_CLOSE", r == (False, 10.0, ""), str(r))
r = plan("SELL", 10, 10, -5.0, min_ok=OK)
check("PAST_TARGET_SENDS_OWNED_SIZE_NOT_CLAMPED", r == (False, 10.0, ""), str(r))  # Boss line 9: net -5 is not flat
r = plan("SELL", 10, 10, 100.0, min_ok=OK)
check("NEVER_CLOSES_MORE_THAN_THE_LEADER_CLOSE", r == (False, 10.0, ""), str(r))
check("AGGREGATE_FLAT_DOES_NOT_VETO_RECORDED_OWNERSHIP", plan("SELL", 1, 1, 0.0, min_ok=OK) == (False, 1.0, ""))
check("WALLET_CLOSE_ONLY_CLOSE_IS_SIZED_LIKE_ANY_OTHER", plan("SELL", 10, 10, 10, mode="CLO", min_ok=OK) == (False, 10.0, ""))
check("WALLET_CLOSE_ONLY_CLOSE_ABOVE_NET_SENDS_OWNED", plan("SELL", 10, 5, 5, mode="CLO", min_ok=OK) == (False, 10.0, ""))
# header CLOSE ONLY control: leader side only (no leader entries); the follower side is sized like any close
check("HEADER_CLOSE_ONLY_CLOSE_IS_SIZED_LIKE_ANY_OTHER", plan("SELL", 10, 10, 10, gmode="CLOSE", min_ok=OK) == (False, 10.0, ""))
check("HEADER_CLOSE_ONLY_CLOSE_ABOVE_NET_SENDS_OWNED", plan("SELL", 10, 5, 5, gmode="CLOSE", min_ok=OK) == (False, 10.0, ""))
check("HEADER_CLOSE_ONLY_CLOSE_STILL_NEVER_EXCEEDS_THE_LEADER_CLOSE", plan("SELL", 10, 10, 100.0, gmode="CLOSE", min_ok=OK) == (False, 10.0, ""))
check("HEADER_CLOSE_ONLY_DUST_STAYS_REDUCE_ONLY", plan("SELL", 0.01, 0.01, 0.01, dust=True, gmode="CLOSE") == (True, 0.01, ""))
check("DUST_WHOLE_POSITION_STAYS_REDUCE_ONLY", plan("SELL", 0.01, 0.01, 0.01, dust=True) == (True, 0.01, ""))
check("UNREADABLE_EXCHANGE_SENDS_OWNED_SIZE_NOT_REDUCE_ONLY", plan("SELL", 10, 10, 10, readable=False) == (False, 10, ""))  # Boss line 9
check("ENTRY_IS_UNCHANGED", plan("BUY", 10, 0, 0, lifecycle_exit=False) == (False, 10, ""))
check("SWITCH_OFF_FALLBACK_IS_REDUCE_ONLY", plan("SELL", 10, 10, 10, env="false") == (True, 10, ""))
check("LEDGER_MAY_LAG_SENDS_OWNED_NOT_REDUCE_ONLY", plan("SELL", 10, 10, 4, lag=True) == (False, 10, ""))  # Boss 30 Nov 12:50Z: was reduce-only fallback
check("NO_TRIM_SO_MIN_NOTIONAL_NEVER_FORCES_REDUCE_ONLY", plan("SELL", 10, 10, 4, min_ok=lambda s: False) == (False, 10.0, ""))  # edge of line 9
check("NO_MIN_CHECK_ABOVE_NET_SENDS_OWNED_NOT_REDUCE_ONLY", plan("SELL", 10, 10, 4) == (False, 10.0, ""))  # edge of line 9
check("SHORT_SLEEVE_BUY_CLOSE", plan("BUY", 10, -10, -10, min_ok=OK) == (False, 10.0, ""))
check("PURE_REDUCTION_OPPOSING_WITHIN_NET_NOT_REDUCE_ONLY", plan("SELL", 5, 20, 20, min_ok=OK) == (False, 5.0, ""))
check("OVERSIZED_CLOSE_SENDS_OWNED_NOT_REDUCE_ONLY", plan("SELL", 12, 0, 8, min_ok=OK) == (False, 12.0, ""))  # edge of line 9 (23:46Z)
check("SAME_SIDE_CLOSE_PRESERVES_EXISTING_BEHAVIOR", plan("BUY", 5, 20, 10, min_ok=OK) == (False, 5.0, ""))
# ---- Boss line 9 (ops/BOSS_RULES_CHECKLIST.md, 18 Nov 13:10Z "WE COPY THE LEADER"), pinned exactly ----
# "A close sends the fill-proven owned size, NOT clamped to the exchange net. Unreadable net: re-read once, then send
#  the owned size, not reduce-only. Aggregate flatness does not veto an owned close."
check("LINE9_ABOVE_NET_EDGE_SENDS_OWNED_NOT_REDUCE_ONLY", plan("SELL", 10, 10, 4, min_ok=OK) == (False, 10.0, ""),
      str(plan("SELL", 10, 10, 4, min_ok=OK)))
check("LINE9_READABLE_FLAT_NET_SENDS_OWNED_SIZE", plan("SELL", 10, 10, 0.0, min_ok=OK) == (False, 10.0, ""))
check("LINE9_UNREADABLE_NET_SENDS_OWNED_SIZE_NOT_REDUCE_ONLY", plan("SELL", 10, 10, 10, readable=False) == (False, 10.0, ""),
      str(plan("SELL", 10, 10, 10, readable=False)))

# ---- gateway ownership pins (Boss line 9): no ownership record sends nothing and alerts; unreadable net re-read once ----
def _gate_me():
    me = SimpleNamespace(_alert_close_nothing_held=lambda *a, **k: None, _sleeve_now=lambda *a: 1.0, owed=SimpleNamespace(clear=lambda *a: None, get=lambda *a: None), _with_owed_drain=lambda *a, **k: a[2], _held_resend=lambda *a, **k: 0.0, _settle_owed_drain=lambda *a, **k: None, ledger=Ledger(0.0))
    me._audit_proof_block_reason = lambda: ""
    me._persisted_exchange_positions = lambda: ({"RESOLV": 0.0}, "")
    me._manual_sleeves_for_coin = lambda key: []          # no ownership record for this coin/wallet
    me._ownership_gate_block = c.SenderGateway._ownership_gate_block
    me._hold_close_no_ownership = lambda *a, **k: None   # the hold is tested in test_close_held_no_ownership.py
    return me
close_intent = SimpleNamespace(fill=SimpleNamespace(leader_wallet="0xabc", coin="RESOLV"), copy_side="SELL", copy_size=10.0,
                               reason="REDUCE", reduce_only_intended=True, notes="", wallet_position_before=10.0,
                               intent_id="gate-pin")
ok_gate, block = c.SenderGateway._pre_send_ownership_gate(_gate_me(), close_intent)
check("NO_OWNERSHIP_RECORD_CLOSE_SENDS_NOTHING", ok_gate is False and block.get("exchange_called") is False,
      str(block.get("status")))
check("NO_OWNERSHIP_RECORD_CLOSE_ALERTS_FOR_RECONCILIATION",
      block.get("write_reconciliation") is True and "NO_SEND" in str(block.get("operator_action")),
      str(block.get("operator_action")))

# unreadable net: the close path re-reads the exchange exactly once, then sends the owned size (not reduce-only)
reads = []
me = SimpleNamespace(_alert_close_nothing_held=lambda *a, **k: None, _sleeve_now=lambda *a: 10.0, owed=SimpleNamespace(clear=lambda *a: None, get=lambda *a: None), _with_owed_drain=lambda *a, **k: a[2], _held_resend=lambda *a, **k: 0.0, _settle_owed_drain=lambda *a, **k: None, ledger=Ledger(10.0), cfg=SimpleNamespace(wallet_mode=lambda w: "ON", send_mode_now=lambda: "ON"))
me._fill_proven_owned = lambda *a: 10.0
me._floor_wire_size = lambda s, d: math.floor(s * 10 ** d + 1e-9) / 10 ** d
me._is_close_intent = lambda i: True
me._persisted_exchange_positions = lambda: ({}, "exchange snapshot unavailable")
def _unreadable_once(coin):
    reads.append(coin)
    return None
me._fresh_exchange_net = _unreadable_once
intent = SimpleNamespace(fill=SimpleNamespace(leader_wallet="0xabc", coin="RESOLV"), copy_side="SELL", copy_size=10,
                         notes="", reason="REDUCE", wallet_position_before=10.0)
out = c.SenderGateway._close_wire_plan(me, intent, 10, 2, lambda s: True, {}, False)
check("UNREADABLE_NET_RE_READ_EXACTLY_ONCE", len(reads) == 2, f"reads={len(reads)}")
check("UNREADABLE_NET_SENDS_OWNED_SIZE_AFTER_RE_READ", out == (False, 10, ""), str(out))

# ---- edge of line 9 (Boss 30 Nov 12:50Z: owned size, not net-adjusted): owned close above a READABLE net, no owed ----
del OWED[:]
r = plan("SELL", 12, 12, 10, min_ok=OK)
check("NET10_OWNED12_SENDS_OWNED_12_NOT_REDUCE_ONLY", r == (False, 12.0, ""), str(r))
check("NET10_OWNED12_WRITES_NO_OWED", OWED == [], str(OWED))
del OWED[:]
r = plan("SELL", 4, 4, 10, min_ok=OK)
check("NET10_OWNED4_NOT_REDUCE_ONLY", r == (False, 4.0, "") and OWED == [], str(r))
r = plan("BUY", 12, -10, -10, min_ok=OK)
check("SHORT_SIDE_MIRROR_NET10_OWNED12_NOT_REDUCE_ONLY", r == (False, 12.0, "") and OWED == [], str(r))
del OWED[:]
r = plan("SELL", 12, 12, 0.0, min_ok=OK)
check("READABLE_FLAT_NET_STILL_SENDS_OWNED_SIZE_AT_EDGE", r == (False, 12.0, "") and OWED == [], str(r))

# Flat-net ruling (12-10 18:02Z): exchange and whole-coin ledger both flat means nothing is sent, and an alert is raised.
# The 12-07 expectation (send the owned 10 when an opposing sleeve nets the account flat) is retired. The core cannot tell
# this apart from an opposing sleeve, because it only sees the whole-coin net, so both cases are expected to refuse here.
flat_net_clears = []
r = plan("SELL", 10, 0, 0.0, min_ok=OK, clear_calls=flat_net_clears)
check("AGGREGATE_FLAT_NET_SENDS_NOTHING_AND_ALERTS_OR_CLEAR_OWED",
      r == (False, 0.0, r[2]) and "nothing to close" in r[2] and "alerted" in r[2] and flat_net_clears == [],
      f"result={r}, owed_clear_calls={flat_net_clears}")

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
if __name__ == "__main__":
    raise SystemExit(1 if failed else 0)


def test_recorded_checks_pass():
    # pytest: the checks ran at import; any recorded FAIL is a test failure. Script mode keeps its exit code.
    bad = [n for n, ok in R if not ok]
    assert not bad, "failed checks: %s" % bad
