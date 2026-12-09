"""Line 9 of ops/BOSS_RULES_CHECKLIST.md (18 Nov 13:10Z): "No ownership record: send nothing and alert. A held close is
re-sent by the owed-close queue once ownership appears." Red-first test of the held-close writer and re-send.
Behaviour: a close the ownership gate refuses is HELD in the owed queue (once per intent) and alerted. When an owned close
later goes out for the same leader and coin, the held size is re-sent with it, capped at what we own (never past the
owned sleeve, never more than the held amount), not reduce-only, and settled by the filled size.
Run from _archive/hl_stage2: python -u test_close_held_no_ownership.py   (also runs under pytest)"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="held_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0", "HL_LIVE_PREWARM_SYMBOL_META": "0",
    "HL_LIVE_PREWARM_SDK_CLIENT": "0", "HL_LIVE_HOT_SEND_WORKERS": "1", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
    "HL_LIVE_MISSED_ENTRY_RULE": "1", "HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64,
})
import HL_Live_Copy_Service_Core as c

R = []
def check(n, ok, d=""):
    R.append((n, bool(ok))); print(("PASS" if ok else "FAIL"), n, d); print("RESULT::%s_%s" % (n, "PASS" if ok else "FAIL"))

LEADER = "0x" + "a" * 40
OK = lambda s: True
c.USER_WALLET = "0x" + "c" * 40
_n = [0]

def world(sleeves, ex_net):
    """A real ledger with {wallet: size} sleeves on BTC, a private owed queue, and a stubbed exchange read."""
    _n[0] += 1
    led = c.ManualLedger(path=tmp / ("l%d.json" % _n[0]))
    for w, size in sleeves.items():
        led.sleeve(w, "BTC")["signed_size"] = size
    led._recompute_net(led.data)
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), led)
    gw.owed = c.OwedCloseQueue(tmp / ("owed%d.json" % _n[0]))
    gw._audit_proof_block_reason = lambda: ""
    gw._persisted_exchange_positions = lambda: ({"BTC": ex_net}, "")
    gw._fresh_exchange_net = lambda coin: ex_net
    return gw, led

def close(side, size, iid):
    from types import SimpleNamespace
    fill = c.LeaderFill("f-" + iid, LEADER, "BTC", side, 100.0, size, c.utc_now_ms(), "TEST")
    return c.Intent("held-" + iid, fill, side, size, size * 100.0, "LIVE", "fixed", "EXIT_ALLOWED", "EXIT",
                    "s1", "", "LONG", size, size, True, True, c.utc_now_ms(), "lifecycle=EXIT;")

def run_checks():
    R.clear()
    # H1: no ownership record (no sleeve for this leader; the exchange holds 1.0): the gate refuses and HOLDS the close
    gw, led = world({}, 1.0)
    ok, block = gw._pre_send_ownership_gate(close("SELL", 1.0, "h1"))
    e = gw.owed.get(LEADER, "BTC")
    check("NO_OWNERSHIP_CLOSE_IS_REFUSED", ok is False, str(block.get("status")))
    check("NO_OWNERSHIP_CLOSE_IS_HELD", e is not None and e.get("held") is True and abs(e["owed"] - 1.0) < 1e-9, str(e))
    # H2: the same close attempt is never held twice
    gw._pre_send_ownership_gate(close("SELL", 1.0, "h1"))
    e = gw.owed.get(LEADER, "BTC")
    check("HELD_CLOSE_NOT_HELD_TWICE", e is not None and abs(e["owed"] - 1.0) < 1e-9, str(e))
    # A leader entry after the held close cannot make that old close actionable.
    led.sleeve(LEADER, "BTC")["signed_size"] = 1.0
    led._recompute_net(led.data)
    timing = {}
    plan = gw._close_wire_plan(close("SELL", 0.5, "entry-after-held"), 0.5, 2, OK, timing, False)
    check("LATER_LEADER_ENTRY_CANNOT_ACTIVATE_OLD_HELD_CLOSE",
          plan == (False, 0.5, "") and "owed_drain" not in timing,
          f"plan={plan} timing={timing}")
    # H3: ownership appears (our sleeve 1.0, exchange 1.0); an owned close of 0.5 goes out with the held 0.5: 1.0 total
    gw, led = world({LEADER: 1.0}, 1.0)
    gw.owed = c.OwedCloseQueue(tmp / "h3.json")
    gw.owed.add(LEADER, "BTC", "SELL", 0.5, "held-h3", c.utc_now_ms(), held=True)
    gw._pre_send_ownership_gate  # real gate, not used here
    timing = {}
    plan = gw._close_wire_plan(close("SELL", 0.5, "o3"), 0.5, 2, OK, timing, False)
    check("HELD_CLOSE_RESENT_WHEN_OWNERSHIP_APPEARS", plan == (False, 1.0, "") and abs(timing.get("owed_drain", 0) - 0.5) < 1e-9,
          f"plan={plan} timing={timing}")
    # H4: settled by the filled size: the held part is cleared once it fills
    gw._settle_owed_drain(close("SELL", 0.5, "o3"), timing, 1.0)
    check("HELD_CLOSE_SETTLED_BY_FILL", gw.owed.get(LEADER, "BTC") is None, str(gw.owed.get(LEADER, "BTC")))
    # H5: never past what we own: held 2.0, sleeve 1.0, owned close 0.5 -> 0.5 + 0.5 = 1.0 total, 1.5 still held
    gw, led = world({LEADER: 1.0}, 1.0)
    gw.owed = c.OwedCloseQueue(tmp / "h5.json")
    gw.owed.add(LEADER, "BTC", "SELL", 2.0, "held-h5", c.utc_now_ms(), held=True)
    timing = {}
    plan = gw._close_wire_plan(close("SELL", 0.5, "o5"), 0.5, 2, OK, timing, False)
    check("HELD_RESEND_CAPPED_AT_OWNED_SLEEVE", plan == (False, 1.0, "") and abs(timing.get("owed_drain", 0) - 0.5) < 1e-9,
          f"plan={plan} timing={timing}")
    gw._settle_owed_drain(close("SELL", 0.5, "o5"), timing, 1.0)
    e = gw.owed.get(LEADER, "BTC")
    check("HELD_REMAINDER_STAYS_HELD", e is not None and abs(e["owed"] - 1.5) < 1e-9, str(e))
    # H7 (reviewer, 6c3fae14): an EXISTING non-held entry (legacy excess) that receives a held close must become held,
    # otherwise the held re-send never fires. Owed sums: 14 legacy + 1 held = 15, and the re-send is capped at the sleeve.
    gw, led = world({LEADER: 7.0}, 7.0)
    gw.owed = c.OwedCloseQueue(tmp / "h7.json")
    gw.owed.add(LEADER, "BTC", "SELL", 14.0, "legacy-h7", c.utc_now_ms())
    gw.owed.add(LEADER, "BTC", "SELL", 1.0, "held-h7", c.utc_now_ms(), held=True)
    e = gw.owed.get(LEADER, "BTC")
    check("HELD_ADD_ON_LEGACY_ENTRY_MARKS_IT_HELD", e is not None and e.get("held") is True and abs(e["owed"] - 15.0) < 1e-9, str(e))
    timing = {}
    plan = gw._close_wire_plan(close("SELL", 5.0, "o7"), 5.0, 2, OK, timing, False)
    check("HELD_RESEND_FIRES_ON_LEGACY_ENTRY_CAPPED_AT_SLEEVE", plan == (False, 7.0, "") and abs(timing.get("owed_drain", 0) - 2.0) < 1e-9,
          f"plan={plan} timing={timing}")
    # Aggregate flatness does not prove this leader's sleeve is flat, so its held close remains queued.
    gw, led = world({LEADER: 1.0}, 0.0)
    gw.owed = c.OwedCloseQueue(tmp / "h8.json")
    gw.owed.add(LEADER, "BTC", "SELL", 1.0, "held-h8", c.utc_now_ms(), held=True)
    plan = gw._close_wire_plan(close("SELL", 1.0, "o8"), 1.0, 2, OK, {}, False)
    entry = gw.owed.get(LEADER, "BTC")
    check("AGGREGATE_FLAT_PRESERVES_HELD_ENTRY", plan == (False, 1.0, "") and entry is not None and entry.get("held") is True,
          f"plan={plan} owed={entry}")
    # H6: the other side never drains a held close
    gw, led = world({LEADER: -1.0}, -1.0)
    gw.owed = c.OwedCloseQueue(tmp / "h6.json")
    gw.owed.add(LEADER, "BTC", "SELL", 1.0, "held-h6", c.utc_now_ms(), held=True)
    timing = {}
    plan = gw._close_wire_plan(close("BUY", 0.5, "o6"), 0.5, 2, OK, timing, False)
    check("HELD_CLOSE_NOT_RESENT_ON_OPPOSITE_SIDE", "owed_drain" not in timing and plan[1] == 0.5, f"plan={plan} timing={timing}")

def test_held_close_writer_and_resend():
    run_checks()
    bad = [n for n, ok in R if not ok]
    assert bad == [], "failed checks: %s" % bad

if __name__ == "__main__":
    run_checks()
    failed = [n for n, ok in R if not ok]
    print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
    raise SystemExit(1 if failed else 0)
