"""ALERT (red-first, stub sink, no network): the monitor pushes one Telegram alert per ACTIVE_RED fault, does not repeat
while the fault persists, re-arms after the fault clears, and the first successful send after failed cycles does not
burst one message per missed cycle.

The monitor is imported read-only from trading_stack\\_tools. Its state file is redirected to a temp path so the live
hl_monitor_state.json is never written. Telegram is stubbed: urlopen is replaced, no request leaves the process.

Run: env -u PYTHONPATH PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python test_alert_monitor_dedup_red.py < /dev/null
"""
import json
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True  # never write __pycache__ into the live trading_stack folder
sys.path.insert(0, r"C:\Users\wigmore\trading_stack\_tools")
import hl_monitor as m  # noqa: E402

# Scope: this test is about the dedup and re-arm logic for ACTIVE_RED integrity faults. The real collector also reads the
# reconciliation and watchdog files, which this fixture does not provide; their "unavailable" faults are filtered out here.
_REAL_COLLECT = m.collect_red_faults


def _integrity_only(config, state=None):
    return {k: v for k, v in _REAL_COLLECT(config, state).items() if k.startswith(("integrity:", "input:integrity"))}


m.collect_red_faults = _integrity_only

TMP = Path(tempfile.mkdtemp(prefix="alert_dedup_"))
m.STATE_PATH = TMP / "state.json"          # never touch the live state file
os.environ["ALERT_TEST_TOKEN_ENV"] = "stub-token"  # stub names only, used by the stubbed sink
os.environ["ALERT_TEST_CHAT_ENV"] = "stub-chat"

SENT = []          # every stubbed Telegram send, in order
SEND_RESULT = {"ok": True}


class _Resp:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _fake_urlopen(request, timeout=None):
    if not SEND_RESULT["ok"]:
        raise OSError("stub sink failure")
    SENT.append(urllib.parse.parse_qs(request.data.decode("utf-8")).get("text", [""])[0])
    return _Resp()


import urllib.parse  # noqa: E402
urllib.request.urlopen = _fake_urlopen

AUDIT = TMP / "audit"
AUDIT.mkdir()
INTEG = AUDIT / "live_integrity_status.json"
CONFIG = {"audit_dir": str(AUDIT), "push_env": {"bot_token": "ALERT_TEST_TOKEN_ENV", "chat_id": "ALERT_TEST_CHAT_ENV"}}


def write_integrity(red_ids):
    rows = [{"row_id": rid, "state": "ACTIVE_RED"} for rid in red_ids]
    INTEG.write_text(json.dumps({"status": "RED" if rows else "GREEN", "reasons": [],
                                 "hard_copy_invariant": {"counts": {"ACTIVE_RED": len(rows)}, "rows": rows}}),
                     encoding="utf-8")


def cycle(state):
    """One monitor pass over the red faults, the same call the monitor makes each cycle."""
    alerts = m.process_red_faults(CONFIG, state)
    return alerts


R = []


def check(name, ok, detail=""):
    R.append(bool(ok))
    print("RESULT::%s_%s" % (name, "PASS" if ok else "FAIL"))
    if detail and not ok:
        print("DETAIL::%s" % (detail,))


def fresh_state():
    return {}


# A1: one ACTIVE_RED fault -> exactly one push.
write_integrity(["r1"])
st = fresh_state()
cycle(st)
check("ALERT1_ONE_PUSH_PER_NEW_FAULT", len(SENT) == 1 and "integrity fault" in SENT[0], SENT)

# A2: the fault persists over many cycles -> no repeat pushes.
for _ in range(5):
    cycle(st)
check("ALERT2_NO_REPEAT_WHILE_FAULT_PERSISTS", len(SENT) == 1, SENT)

# A3: a second fault appears while the first persists -> exactly one more push (for the new fault only).
write_integrity(["r1", "r2"])
cycle(st)
check("ALERT3_NEW_FAULT_PUSHES_ONCE_OLD_DOES_NOT", len(SENT) == 2, SENT)

# A4: fault clears -> state forgets it; the fault reappears -> one new push (re-armed).
write_integrity([])
cycle(st)
check("ALERT4_CLEAR_RESETS_STATE", "integrity" not in " ".join(str(k) for k in st.get("red_sent", [])), st.get("red_sent"))
write_integrity(["r1"])
cycle(st)
check("ALERT5_RE_ARMS_AFTER_CLEAR", len(SENT) == 3, SENT)

# A6: sink not configured (env absent) for N cycles -> nothing sent and nothing recorded (retries each cycle).
SENT.clear()
st = fresh_state()
os.environ.pop("ALERT_TEST_TOKEN_ENV")
write_integrity(["r1", "r2", "r3"])
for _ in range(10):
    cycle(st)
recorded_while_unconfigured = list(st.get("red_sent", []))
check("ALERT6_NOT_CONFIGURED_SENDS_NOTHING_AND_RECORDS_NOTHING",
      SENT == [] and recorded_while_unconfigured == [], (SENT, recorded_while_unconfigured))

# A7: env set after N failed cycles -> one push per CURRENT fault, once; no burst per missed cycle, no repeats after.
os.environ["ALERT_TEST_TOKEN_ENV"] = "stub-token"
cycle(st)
first_after = len(SENT)
for _ in range(5):
    cycle(st)
check("ALERT7_FIRST_SEND_AFTER_CONFIG_IS_ONE_PER_FAULT_NOT_PER_CYCLE",
      first_after == 3 and len(SENT) == 3, (first_after, len(SENT), SENT))

# A8: the sink fails (HTTP/network error) -> the fault is not recorded, so it is retried next cycle (not silently lost).
SENT.clear()
st = fresh_state()
SEND_RESULT["ok"] = False
write_integrity(["r9"])
cycle(st)
cycle(st)
recorded_on_fail = list(st.get("red_sent", []))
SEND_RESULT["ok"] = True
cycle(st)
check("ALERT8_SINK_FAILURE_IS_RETRIED_NOT_LOST", recorded_on_fail == [] and len(SENT) == 1,
      (recorded_on_fail, SENT))

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
raise SystemExit(0 if all(R) else 1)
