"""Stale WS snapshot copy is deferred to the leader poll (any-age replay). The poll can only re-read it while the saved
cursor stays at or before the fill time, so the cursor must not pass a stale-deferred fill until it is handled.
Red on the pin: the cursor moved past (fills were then never decided). Run: python test_stale_snapshot_cursor_floor.py"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.update({"HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64,
                   "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
                   "HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(prefix="stale_cursor_")})
import HL_Live_Copy_Service_Core as core  # noqa: E402

W = "0x" + "7f" * 20
T_FILL = 1_000_000


def _engine():
    e = SimpleNamespace(_deferred_lock=threading.RLock(), _queued_lock=threading.RLock(), _idem_lock=threading.Lock(),
                        _pending_ts={}, _deferred={}, _idem_accepted=set(), dedupe=SimpleNamespace(processed=set()))
    e._guard_key = lambda f: "%s:%s" % (f.leader_wallet, f.leader_fill_id)
    for n in ("leader_cursor_next", "_hold_cursor_for_stale", "_process_leader_fill_stale_hold"):
        if hasattr(core.LiveCopyCore, n):
            setattr(e, n, getattr(core.LiveCopyCore, n).__get__(e))
    return e


def _fill(fid):
    return SimpleNamespace(leader_wallet=W, leader_fill_id=fid, timestamp_ms=T_FILL)


def test_merged_head_floor_is_its_earliest_sibling_not_the_head_time():
    e = _engine()
    head = SimpleNamespace(leader_wallet=W, leader_fill_id="head-3", timestamp_ms=T_FILL + 600_000,
                           enable_members=({"timestamp_ms": T_FILL}, {"timestamp_ms": T_FILL + 300_000}, {"timestamp_ms": T_FILL + 600_000}))
    _hold(e, head)
    assert core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 9_000_000) == T_FILL, "siblings older than the head time would be skipped"


def _hold(e, f):
    core.LiveCopyCore._hold_cursor_for_stale(e, f)


def test_cursor_stays_at_stale_deferred_fill_until_handled():
    e, f = _engine(), _fill("head-1")
    _hold(e, f)
    assert core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 3_600_000) == T_FILL, "cursor passed an undecided stale fill"
    e._idem_accepted.add(e._guard_key(f))  # the poll re-read it and decided it
    assert core.LiveCopyCore.leader_cursor_next(e, W, T_FILL + 3_600_000) == T_FILL + 3_600_000, "floor must release once handled"


def test_floor_is_per_wallet_and_released_by_dedupe_processed():
    e, f = _engine(), _fill("head-2")
    _hold(e, f)
    other = "0x" + "11" * 20
    assert core.LiveCopyCore.leader_cursor_next(e, other, 5_000_000) == 5_000_000, "another leader's cursor must not be held"
    e.dedupe.processed.add("head-2")
    assert core.LiveCopyCore.leader_cursor_next(e, W, 5_000_000) == 5_000_000


if __name__ == "__main__":
    failed = 0
    names = [n for n in list(globals()) if n.startswith("test_")]
    for name in names:
        try:
            globals()[name]()
            print("PASS", name)
        except Exception as exc:  # a missing helper is a red, not a crash
            failed += 1
            print("FAIL", name, type(exc).__name__, exc)
    print("TOTAL=%d FAILED=%d" % (len(names), failed))
    sys.exit(1 if failed else 0)
