"""Standing-close age cancel at the default 300 s (coordinator 10 Dec, gap 2). Uses the DEFAULT maximum age (the env var is
left unset), so the test proves the shipped behaviour: a standing close younger than 300 s stays, one older is cancelled
by guard_standing_closes and its row is removed. Run (from _archive/hl_stage2):
HL_LIVE_ENV_FILE=/nonexistent python -u test_standing_close_age_300_20261210.py"""
import os, sys, tempfile, threading
from pathlib import Path
from types import SimpleNamespace
tmp = Path(tempfile.mkdtemp(prefix="sg300_"))
os.environ.pop("HL_LIVE_STANDING_CLOSE_MAX_AGE_SEC", None)   # shipped default must be 300
os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_STANDING_GUARD_SEC": "0"})
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import HL_Live_Copy_Service_Core as c

R = []
def check(n, ok, d=""):
    R.append((n, bool(ok))); print(("PASS" if ok else "FAIL"), n, d); print("RESULT::%s_%s" % (n, "PASS" if ok else "FAIL"))

class Ledger:
    def sleeve(self, w, coin): return {"signed_size": 10.0}
    def coin_net(self, k): return 10.0
class Audit:
    def __init__(self): self.rows = []
    def append_reconciliation(self, *a, **k): self.rows.append((a, k))

def run(age_s):
    audit = Audit(); cancels = []
    row = {"oid": "7", "coin": "BTC", "sdk_coin": "BTC", "size": 10.0, "side": "SELL", "intent_id": "i1", "reduce_only": False,
           "sleeve_signed": 10.0, "wallet": "0xw", "led_net": 10.0, "sleeve_tol": 0.0, "placed_ms": c.utc_now_ms() - int(age_s * 1000)}
    me = SimpleNamespace(_resting_lock=threading.RLock(), _standing_closes={"s1": row}, ledger=Ledger(), audit=audit,
                         _standing_guard_ms=0, cfg=SimpleNamespace(send_mode_now=lambda: "ON", master_switch_now=lambda: True))
    me._fresh_exchange_net = lambda coin: 10.0          # account still holds the full target, so only age can cancel
    me._exchange_client_for_coin = lambda coin: (object(), "BTC")
    me._cancel_order = lambda ex, sdk, oid: (cancels.append(oid), {"response": {"data": {"statuses": ["success"]}}})[1]
    n = c.SenderGateway.guard_standing_closes(me)
    return n, cancels, dict(me._standing_closes), audit.rows

n, can, left, _ = run(299)
check("AGE_299S_STANDING_CLOSE_STAYS", n == 0 and not can and "s1" in left, str((n, can)))
n, can, left, rows = run(301)
check("AGE_301S_STANDING_CLOSE_IS_CANCELLED", n == 1 and can == ["7"] and "s1" not in left, str((n, can)))
check("AGE_301S_CANCEL_IS_RECORDED", bool(rows) and rows[0][1].get("terminal_state") == "STANDING_CLOSE_CANCELLED_BY_GUARD",
      str([r[1].get("terminal_state") for r in rows]))
n, can, left, _ = run(300.0)
check("AGE_EXACTLY_300S_IS_NOT_YET_CANCELLED", n == 0 and "s1" in left, str((n, can)))

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
if __name__ == "__main__":
    raise SystemExit(1 if failed else 0)


def test_recorded_checks_pass():
    bad = [n for n, ok in R if not ok]
    assert not bad, "failed checks: %s" % bad
