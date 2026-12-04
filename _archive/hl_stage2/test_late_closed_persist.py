#!/usr/bin/env python3
"""A late-closed leader fill logged once must stay logged once across a restart.

Red before the fix: the late-closed rows put the id into dedupe.processed directly, so it never reached the
JSONL, and every restart re-wrote the same MISSED_ENTRY_LEADER_ALREADY_CLOSED row (HYPE 0x4fd3016c, 09:44/12:28/12:48).
Run: python test_late_closed_persist.py   # exit 0 = pass. No network, no orders."""
import sys
import tempfile
import threading
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as core  # noqa: E402


class _Audit:
    def __init__(self):
        self.rows = []

    def append_reconciliation(self, event, status, **kw):
        self.rows.append((event, status, kw))


def _reload_ids(state_dir: Path) -> set:
    s = core.DedupeStore({"live_start_ms": 1}, state_dir=state_dir)
    s._load_from_jsonl(state_dir / core.DEDUPE_IDS_JSONL_NAME)
    return set(s.processed)


def _run() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="late_closed_"))
    store = core.DedupeStore({"live_start_ms": 1}, state_dir=tmp)
    fake = types.SimpleNamespace(dedupe=store, _idem_lock=threading.Lock(), _idem_accepted=set(), audit=_Audit())
    fill = types.SimpleNamespace(leader_fill_id="0xLATE", leader_wallet="0x4fd3016c", coin="HYPE", side="BUY",
                                 size=1.0, raw={"merged_fill_ids": ["0xSIB"]})
    core.LiveCopyCore._rows_for_closed_late_siblings(fake, fill, "leader position back to flat later")
    store.flush_jsonl()
    ids = _reload_ids(tmp)
    ok = "0xSIB" in ids
    print(("PASS" if ok else "FAIL") + ": netted sibling id survives a restart (no re-log)")
    rows_ok = len(fake.audit.rows) == 1
    print(("PASS" if rows_ok else "FAIL") + ": exactly one row written for the sibling")
    return 0 if (ok and rows_ok) else 1


if __name__ == "__main__":
    sys.exit(_run())
