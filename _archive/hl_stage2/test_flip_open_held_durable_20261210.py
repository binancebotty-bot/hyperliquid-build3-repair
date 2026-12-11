"""Red-first (Dash d6fbd626 RETURN item 2, coordinator design 10 Dec): a flip's opening leg deferred on unreadable truth is
persisted as a held ENTRY before its close is sent and before the parent fill is confirmed. It is forced to lifecycle
ENTRY (never an EXIT while the close is unsettled), survives a restart, is never terminal-dropped, and is re-offered only
when truth is readable and the fill is fresh; otherwise it stays held with a visible alert.
Run: python -I -u test_flip_open_held_durable_20261210.py   (from _archive/hl_stage2)"""
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="flip_open_held_"))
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


def open_intent(source="REPLAY", ts=None, notes="lifecycle=ENTRY"):
    ts = c.utc_now_ms() if ts is None else ts
    fill = c.LeaderFill("flip-fill:open", LEADER, "BTC", "BUY", 90000.0, 2.0, ts, source)
    return c.Intent(
        intent_id="flip-open-intent", fill=fill, copy_side="BUY", copy_size=2.0, copy_notional=180000.0,
        wallet_mode="LIVE", copy_mode="fixed", decision="SEND_BLOCKED_RISK",
        reason="SEND_BLOCKED_RISK: exchange truth unreadable (snapshot unavailable)", sleeve_id="leader|BTC",
        position_id="", position_direction_before="SHORT", wallet_position_before=-1.0, coin_net_before=-1.0,
        reduce_only_intended=False, reduce_only_sent_planned=False, created_at_ms=c.utc_now_ms(), notes=notes)


def open_intent_sized(fill):
    """Fresh live-truth build of the open leg (stub): sized 2.0, ENTRY_ALLOWED."""
    return c.Intent(
        intent_id="flip-open-1", fill=fill, copy_side="BUY", copy_size=2.0, copy_notional=200.0, wallet_mode="LIVE",
        copy_mode="fixed", decision="ENTRY_ALLOWED", reason="ENTRY", sleeve_id="leader|BTC", position_id="",
        position_direction_before="FLAT", wallet_position_before=0.0, coin_net_before=0.0, reduce_only_intended=False,
        reduce_only_sent_planned=False, created_at_ms=c.utc_now_ms(), notes="lifecycle=ENTRY")


def make_holder(path, truth_reason="", sender_ok=True):
    calls, terminals, alerts, recorded = [], [], [], []
    holder = SimpleNamespace(
        _held_path=path, _deferred_lock=threading.Lock(), _deferred_thread=None,
        _send_attempts_path=TMP / "no_history.csv",
        ledger=SimpleNamespace(wallet_coin_position=lambda w, co: 0.0),  # close settled (sleeve flat)
        intent_builder=SimpleNamespace(build=lambda fill, reason="": open_intent_sized(fill)),
        cfg=SimpleNamespace(wallet_admission=lambda wallet: None),
        audit=SimpleNamespace(append_reconciliation=lambda *a, **k: alerts.append((a, k)), append_order_intent=lambda intent: recorded.append(intent.intent_id)),
        # exchange truth lives on the sender, as in production (LiveCopyCore reads it through self.sender)
        sender=SimpleNamespace(send_if_allowed=lambda intent, reason: (calls.append(intent) or (sender_ok, "SENT" if sender_ok else "NOT_READY")),
                               _persisted_exchange_positions=lambda: ({}, truth_reason)),
        _append_send_terminal=lambda *a, **k: terminals.append(a),
        _start_held_entry_thread=lambda: None,
        _TRUTH_HOLD_PREFIXES=M._TRUTH_HOLD_PREFIXES, _TRUTH_UNREADABLE_MARKERS=M._TRUTH_UNREADABLE_MARKERS,
    )
    for name in ("_hold_built_entry", "_hold_flip_open_leg", "_is_unreadable_truth_open", "_persist_held_entries", "_persist_held_entries_strict",
                 "_load_held_entries", "_retry_held_entries", "_flip_open_ready", "_alert_flip_open_held",
                 "_flip_close_settled", "_resize_flip_open", "_release_failed_flip_hold"):
        setattr(holder, name, types.MethodType(getattr(M, name), holder))
    holder._guard_key = M._guard_key  # a static method: no binding
    holder.__dict__["_FLIP_OPEN_NOTE"] = M._FLIP_OPEN_NOTE
    return holder, calls, terminals, alerts


class FlipOpenHeldDurable(unittest.TestCase):
    def test_restart_between_close_and_open_keeps_it_as_entry(self):
        path = TMP / "restart_held.json"
        h1, _c, _t, _a = make_holder(path, truth_reason="snapshot unavailable")
        h1._hold_flip_open_leg(open_intent(), -1)  # written before the close is sent
        self.assertTrue(path.exists(), "held flip open not on disk before the close is sent")
        h2, _c2, _t2, _a2 = make_holder(path)  # fresh process: reload from disk only
        restored = h2._load_held_entries()
        self.assertEqual(restored, 1, "flip open lost across restart")
        _fill, back, _reason = h2._held_entries["flip-open-intent"]
        self.assertEqual(c.classify_send_lifecycle(back), "ENTRY", "restored flip open read as an exit")

    def test_stale_age_open_is_never_terminal_and_stays_held_with_alert(self):
        path = TMP / "stale_held.json"
        h, calls, terminals, alerts = make_holder(path)
        h._hold_flip_open_leg(open_intent(source="WS_SNAPSHOT", ts=1_000), -1)
        h._retry_held_entries()
        self.assertIn("flip-open-intent", h._held_entries, "stale held flip open was dropped")
        self.assertEqual(terminals, [], "stale held flip open was terminal-dropped")
        self.assertEqual(calls, [], "stale held flip open was sent without a fresh fill")
        self.assertTrue(alerts, "no visible alert for a held flip open waiting on a stale fill")
        self.assertIn("flip-open-intent", json.loads(path.read_text(encoding="utf-8"))[0]["intent"]["intent_id"])

    def test_unreadable_truth_keeps_it_held(self):
        path = TMP / "unreadable_held.json"
        h, calls, terminals, _alerts = make_holder(path, truth_reason="snapshot unavailable")
        h._hold_flip_open_leg(open_intent(), -1)
        h._retry_held_entries()
        self.assertIn("flip-open-intent", h._held_entries)
        self.assertEqual(calls, [])
        self.assertEqual(terminals, [])

    def test_ready_fresh_open_is_sent_as_entry_and_clears(self):
        path = TMP / "ready_held.json"
        h, calls, terminals, _alerts = make_holder(path, sender_ok=True)
        # F1 (10 Dec): settled needs a durable settlement record for the flip's own close, not just a flat sleeve.
        h.ledger = SimpleNamespace(wallet_coin_position=lambda w, co: 0.0, _close_reserved=lambda: {},
                                   _close_settled_records=lambda: {"close-intent": {"booked": 1.0}})
        h._hold_flip_open_leg(open_intent(), -1, "close-intent")
        h._retry_held_entries()
        self.assertEqual(len(calls), 1, "ready fresh flip open was not sent")
        self.assertEqual(c.classify_send_lifecycle(calls[0]), "ENTRY")
        self.assertEqual(calls[0].decision, "ENTRY_ALLOWED")
        self.assertNotIn("flip-open-intent", h._held_entries)
        self.assertEqual(terminals, [])

    def test_split_branch_holds_open_leg_before_close_is_sent(self):
        src = (HERE / "HL_Live_Copy_Service_Core.py").read_text(encoding="utf-8")
        at = src.index("if len(intents) > 1 and not is_pre_cutover:")
        hold = src.index("self._hold_flip_open_leg(intent, _pre_sign,", at)
        drop = src.index("intents = intents[:-1]", at)
        send = src.index("for intent in intents:  # flip openings are held durably before this loop", at)
        self.assertTrue(at < hold < drop < send, "flip open leg is not durably held before the close is sent")


if __name__ == "__main__":
    unittest.main(verbosity=2)
