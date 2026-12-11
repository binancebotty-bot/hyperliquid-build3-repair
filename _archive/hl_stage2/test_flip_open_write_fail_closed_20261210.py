"""Red-first (coordinator 10 Dec): if the durable write of a held flip opening leg FAILS, fail closed and loudly.
The close is not sent until the held record is confirmed on disk; the in-memory entry is removed; a CRITICAL row reaches
the banner path (severity=CRITICAL, classified RED).
Run: python -I -u test_flip_open_write_fail_closed_20261210.py   (from _archive/hl_stage2)"""
import os
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="flip_write_fail_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0",
    "HL_LIVE_HL_PRIVATE_KEY": "test-stub-key",
})
sys.path.insert(0, str(HERE))
import sys as _iso_sys, os as _iso_os
_iso_sys.path.insert(0, _iso_os.path.dirname(_iso_os.path.abspath(__file__)))
import _test_isolation  # noqa: F401  (test data and network isolation)
import HL_Live_Copy_Service_Core as c  # noqa: E402

LEADER = "0xa1d4fc32f21d9d77a4c20a6ac4b748815912c07c"
M = c.LiveCopyCore


def open_intent():
    fill = c.LeaderFill("flip-fill:open", LEADER, "BTC", "BUY", 90000.0, 2.0, c.utc_now_ms(), "REPLAY")
    return c.Intent(
        intent_id="flip-open-wf", fill=fill, copy_side="BUY", copy_size=2.0, copy_notional=180000.0,
        wallet_mode="LIVE", copy_mode="fixed", decision="SEND_BLOCKED_RISK",
        reason="SEND_BLOCKED_RISK: exchange truth unreadable (snapshot unavailable)", sleeve_id="leader|BTC",
        position_id="", position_direction_before="SHORT", wallet_position_before=-1.0, coin_net_before=-1.0,
        reduce_only_intended=False, reduce_only_sent_planned=False, created_at_ms=c.utc_now_ms(), notes="lifecycle=ENTRY")


def make_holder(path):
    rows = []
    holder = SimpleNamespace(
        _held_path=path, _deferred_lock=threading.Lock(), _deferred_thread=None,
        _start_held_entry_thread=lambda: None,
        audit=SimpleNamespace(append_reconciliation=lambda *a, **k: rows.append(k)),
        dedupe=SimpleNamespace(release_leader=lambda _fid: None),
    )
    for name in ("_hold_flip_open_leg", "_persist_held_entries_strict"):
        setattr(holder, name, types.MethodType(getattr(M, name), holder))
    holder.__dict__["_FLIP_OPEN_NOTE"] = M._FLIP_OPEN_NOTE
    return holder, rows


class FlipOpenWriteFailClosed(unittest.TestCase):
    def test_successful_write_holds_and_returns_true(self):
        path = TMP / "ok_held.json"
        h, rows = make_holder(path)
        self.assertTrue(h._hold_flip_open_leg(open_intent(), -1))
        self.assertTrue(path.exists())
        self.assertIn("flip-open-wf", h._held_entries)
        self.assertEqual(rows, [])

    def test_failed_write_fails_closed_loudly(self):
        path = TMP / "failed_held.json"
        h, rows = make_holder(path)
        real_write = c.atomic_write_json

        def boom(_path, _payload):
            raise OSError("simulated disk full")

        c.atomic_write_json = boom
        try:
            ok = h._hold_flip_open_leg(open_intent(), -1)
        finally:
            c.atomic_write_json = real_write
        self.assertFalse(ok, "a flip open whose held record is not on disk reported as held")
        self.assertNotIn("flip-open-wf", h._held_entries, "unpersisted entry kept in memory and would be sent later")
        self.assertFalse(path.exists())
        critical = [r for r in rows if r.get("severity") == "CRITICAL"]
        self.assertTrue(critical, "no CRITICAL row for a held flip open that is not durable")
        self.assertEqual(critical[0].get("terminal_state"), "HELD_FLIP_OPEN_NOT_DURABLE")
        self.assertEqual(c.classify_integrity_severity(critical[0]["terminal_state"], "CRITICAL"), "RED")

    def test_split_branch_returns_before_any_close_when_hold_fails(self):
        src = (HERE / "HL_Live_Copy_Service_Core.py").read_text(encoding="utf-8")
        at = src.index("if len(intents) > 1 and not is_pre_cutover:")
        check = src.index("if not self._hold_flip_open_leg(intent, _pre_sign, intents[0].intent_id):", at)
        ret = src.index("return False, \"FLIP_OPEN_NOT_DURABLE\", intent", check)
        drop = src.index("intents = intents[:-1]", at)
        send = src.index("for intent in intents:  # flip openings are held durably before this loop", at)
        self.assertTrue(at < check < ret < drop < send,
                        "the close can be sent before the flip open's held record is confirmed on disk")


if __name__ == "__main__":
    unittest.main(verbosity=2)
