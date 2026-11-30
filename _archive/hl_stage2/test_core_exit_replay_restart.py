"""Exit replay after restart, current behaviour (characterisation): an exit or reduce is never recorded durably, so after a
restart it is offered again (re-send). Entries that were confirmed stay deduped. Nothing here skips a close.
This test locks the re-send side: a later change that skips an unconfirmed exit must fail here.
Run: HL_LIVE_ENV_FILE=/nonexistent python -u test_core_exit_replay_restart.py"""
import json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.update({"HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(), "HL_LIVE_ENV_FILE": "/nonexistent"})
import HL_Live_Copy_Service_Core as c

R = []
def check(n, ok, d=""):
    R.append((n, bool(ok))); print(("PASS" if ok else "FAIL"), n, d); print("RESULT::%s_%s" % (n, "PASS" if ok else "FAIL"))

d = Path(tempfile.mkdtemp(prefix="exit_replay_"))

# process 1: an entry is accepted, its intent is recorded (confirmed); an accepted entry is not yet confirmed; an exit is
# processed the way the engine does it (dedupe.processed.add, line ~10841: exits are not accepted or confirmed)
s1 = c.DedupeStore({}, state_dir=d)
s1.accept_leader("entry-confirmed"); s1.confirm_leader("entry-confirmed")
s1.accept_leader("entry-unconfirmed")
s1.processed.add("exit-1")
s1.flush_jsonl()
check("IN_PROCESS_EXIT_IS_DEDUPED_BEFORE_RESTART", "exit-1" in s1.processed)
lines = (d / c.DEDUPE_IDS_JSONL_NAME).read_text(encoding="utf-8").splitlines()
ids = [json.loads(x)["id"] for x in lines if x.strip()]
check("EXIT_IS_NOT_WRITTEN_DURABLY", "exit-1" not in ids, str(ids))
check("CONFIRMED_ENTRY_IS_WRITTEN_DURABLY", "entry-confirmed" in ids, str(ids))
check("UNCONFIRMED_ENTRY_IS_NOT_WRITTEN_DURABLY", "entry-unconfirmed" not in ids, str(ids))

# process 2 (restart): a new store loads the same files
s2 = c.DedupeStore({}, state_dir=d)
check("RESTART_EXIT_IS_OFFERED_AGAIN", "exit-1" not in s2.processed)
check("RESTART_CONFIRMED_ENTRY_STAYS_DEDUPED", s2.accept_leader("entry-confirmed") is False)
check("RESTART_UNCONFIRMED_ENTRY_IS_REPLAYED", s2.accept_leader("entry-unconfirmed") is True)

failed = [n for n, ok in R if not ok]
print("TOTAL=%d FAILED=%d" % (len(R), len(failed)))
if __name__ == "__main__":
    raise SystemExit(1 if failed else 0)


def test_recorded_checks_pass():
    # pytest: the checks ran at import; any recorded FAIL is a test failure. Script mode keeps its exit code.
    bad = [n for n, ok in R if not ok]
    assert not bad, "failed checks: %s" % bad
