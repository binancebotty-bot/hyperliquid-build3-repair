"""Held-close behaviour pinned to line 9 of ops/BOSS_RULES_CHECKLIST.md (Boss 30 Nov 13:15Z, final): a held close is re-sent
once ownership appears, including when our sleeve reopens after it was held. Nothing prevents a close from going out. (1) pins
the re-send onto a reopened sleeve as intended; (2) requires sizing to retain held debt while the exchange is nonflat,
and lets the sweep clear it only with confirmed flat account truth.
Run from _archive/hl_stage2: python -u test_held_stale_and_flat.py   (also runs under pytest)"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = Path(tempfile.mkdtemp(prefix="heldsf_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0", "HL_LIVE_PREWARM_SYMBOL_META": "0",
    "HL_LIVE_PREWARM_SDK_CLIENT": "0", "HL_LIVE_HOT_SEND_WORKERS": "1", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
    "HL_LIVE_MISSED_ENTRY_RULE": "1", "HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64,
})
# Positive "no fills recorded" marker: a missing fills file is UNKNOWN ownership (owed kept), so tests that expect a
# confirmed-zero ownership write an explicit header-only live_fills.csv into the audit dir first.
_fills_dir = os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "append_only")
os.makedirs(_fills_dir, exist_ok=True)
with open(os.path.join(_fills_dir, "live_fills.csv"), "w", encoding="utf-8") as _fh:
    _fh.write("leader_wallet,coin,side,fill_size,source\n")
import HL_Live_Copy_Service_Core as c

R = []
def check(n, ok, d=""):
    R.append((n, bool(ok))); print(("PASS" if ok else "FAIL"), n, d); print("RESULT::%s_%s" % (n, "PASS" if ok else "FAIL"))

LEADER = "0x" + "a" * 40
OK = lambda s: True
c.USER_WALLET = "0x" + "c" * 40
_n = [0]

def world(sleeves, ex_net):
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
    fill = c.LeaderFill("f-" + iid, LEADER, "BTC", side, 100.0, size, c.utc_now_ms(), "TEST")
    return c.Intent("sf-" + iid, fill, side, size, size * 100.0, "LIVE", "fixed", "EXIT_ALLOWED", "EXIT",
                    "s1", "", "LONG", size, size, True, True, c.utc_now_ms(), "lifecycle=EXIT;")

def run_checks():
    R.clear()
    # (2) Own sleeve is flat but the exchange is still long. Sizing cannot write off the held debt.
    gw, led = world({}, 1.0)
    gw.owed.add(LEADER, "BTC", "SELL", 1.0, "held-sf2", c.utc_now_ms(), held=True)
    original = gw.owed.get(LEADER, "BTC")
    plan = gw._close_wire_plan(close("SELL", 0.5, "o-sf2"), 0.5, 2, OK, {}, False)
    reloaded = c.OwedCloseQueue(gw.owed.path)
    check("FLAT_SLEEVE_NONFLAT_ACCOUNT_KEEPS_HELD_AMOUNT",
          plan[1] == 0.0 and gw.owed.get(LEADER, "BTC") == original
          and reloaded.get(LEADER, "BTC") == original and "held-sf2" not in reloaded._cleared_intent_ids,
          f"plan={plan} reloaded={reloaded.get(LEADER, 'BTC')}")

    # Readable flat exchange and ledger, plus the header-only fill proof, let the sweep settle the debt.
    gw._fresh_exchange_net = lambda coin: 0.0
    gw._owed_stuck_check()
    swept = c.OwedCloseQueue(gw.owed.path)
    check("CONFIRMED_FLAT_ACCOUNT_SWEEP_CLEARS_HELD_AMOUNT",
          swept.get(LEADER, "BTC") is None and "held-sf2" in swept._cleared_intent_ids,
          str(swept.get(LEADER, "BTC")))

    # (1) line 9 re-send on reopen (Boss 13:15Z, accepted): a close held while we hold nothing is re-sent with the owned
    # close once our sleeve appears, even if it reopens later. Owned 0.5 plus held 0.5, capped at the sleeve (1.0).
    gw, led = world({}, 1.0)
    gw.owed.add(LEADER, "BTC", "SELL", 1.0, "held-sf1", c.utc_now_ms(), held=True)
    led.sleeve(LEADER, "BTC")["signed_size"] = 1.0; led._recompute_net(led.data)   # ownership appears
    timing = {}
    plan = gw._close_wire_plan(close("SELL", 0.5, "o-sf1"), 0.5, 2, OK, timing, False)
    check("HELD_CLOSE_RESENT_ON_REOPEN_PER_LINE_9", plan == (False, 1.0, "") and abs(timing.get("owed_drain", 0) - 0.5) < 1e-9,
          f"plan={plan} timing={timing}")

def test_held_stale_and_flat():
    run_checks()
    bad = [n for n, ok in R if not ok]
    assert bad == [], "failed checks: %s" % bad

if __name__ == "__main__":
    run_checks()
    failed = [n for n, ok in R if not ok]
    print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
    raise SystemExit(1 if failed else 0)
