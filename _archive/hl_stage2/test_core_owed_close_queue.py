"""Owed-close queue, class level only: persisted, deduped, side-checked, settled by filled size, alerted once when stuck.
Boss 30 Nov 12:38Z: closes no longer write excess to this queue, so the engine-level excess/drain checks were removed
(see git history on 22a19905). The held-close writer (line 9: no ownership record, re-sent when ownership appears) is not built yet.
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

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
if __name__ == "__main__":
    raise SystemExit(1 if failed else 0)


def test_recorded_checks_pass():
    # pytest: the checks ran at import; any recorded FAIL is a test failure. Script mode keeps its exit code.
    bad = [n for n, ok in R if not ok]
    assert not bad, "failed checks: %s" % bad
