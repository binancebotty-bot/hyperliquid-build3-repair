"""Red-first (Dash residuals on integ 4cc3baeb, durable flip open):
(1) a held flip open is ready only when the close is SETTLED (the ledger has left the pre-flip side), not merely sent;
(2) a stale-truth replay never reuses the zero size recorded when the open was blocked; the open is re-sized from live
    truth, and a zero fresh size keeps it held;
(3) a failed durable write clears the dedupe latch for every merged leader fill, so replay can offer them again.
Run: python -I -u test_flip_open_residuals_20261210.py   (from _archive/hl_stage2)"""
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
TMP = Path(tempfile.mkdtemp(prefix="flip_residuals_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LIVE_CONFIG_FILE": str(TMP / "live_config.json"),
    "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0",
    "HL_LIVE_HL_PRIVATE_KEY": "test-stub-key",
})
sys.path.insert(0, str(HERE))
import sys as _iso_sys, os as _iso_os
_iso_sys.path.insert(0, _iso_os.path.dirname(_iso_os.path.abspath(__file__)))
import _test_isolation  # noqa: F401  (test data and network isolation)
import HL_Live_Copy_Service_Core as c  # noqa: E402

c.follower_mid = lambda coin: 100.0  # the test has no exchange: a fixed follower mid (price is not under test)
for _cls in (c.IntentBuilder, c.SenderGateway):  # ENG-016 reads the follower account: no account here, not under test
    if hasattr(_cls, "_unowned_inventory_block"):
        _cls._unowned_inventory_block = lambda self, fill: ""

W = "0x" + "a" * 40
COIN = "BTC"
M = c.LiveCopyCore


def world(sleeve_signed):
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"snapshot_id": "res-snap"})
    c.atomic_write_json(c.COPY_POLL_STATE_FILE, {"last_exchange_snapshot_refresh_ms": c.utc_now_ms(),
                                                 "last_exchange_snapshot_id": "res-snap"})
    c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON", "min_24h_notional_usd": 0},
                                             "wallets": {W: {"enabled": True, "mode": "ON", "copy_mode": "fixed",
                                                             "fixed_notional": 200.0, "norm_base": 200.0}}})
    led = c.ManualLedger(path=TMP / ("l_%s.json" % str(sleeve_signed).replace("-", "m")))
    led.sleeve(W, COIN)["signed_size"] = float(sleeve_signed)
    try:
        led._recompute_net()
    except Exception:
        pass
    builder = c.IntentBuilder(c.ConfigManager(), led)
    # Follower account truth is readable and flat in this world (the sender stub supplies exchange truth). Without it the
    # read-health hold blocks every opening intent with COPY_ACCOUNT_NOT_CONFIGURED, which is not the case under test.
    builder.follower_exposure = lambda: {"ok": True, "total_usd": 0.0, "by_coin": {}}
    return led, builder


def open_fill(ts=None, source="REPLAY"):
    return c.LeaderFill("res-fill:open", W, COIN, "BUY", 100.0, 2.0, c.utc_now_ms() if ts is None else ts, source)


def blocked_open_intent(fill):
    """The shape the split branch holds: sized 0.0 because the entry was blocked before sizing (stale copy poll)."""
    return c.Intent(
        intent_id="res-open-intent", fill=fill, copy_side="BUY", copy_size=0.0, copy_notional=0.0, wallet_mode="LIVE",
        copy_mode="fixed", decision="SEND_BLOCKED_RISK", reason="COPY_POLL_STALE", sleeve_id="leader|BTC", position_id="",
        position_direction_before="SHORT", wallet_position_before=0.0, coin_net_before=0.0, reduce_only_intended=False,
        reduce_only_sent_planned=False, created_at_ms=c.utc_now_ms(), notes="lifecycle=ENTRY;blocked_before_sizing=true")


def make_holder(path, led, builder, truth_reason="", sender_ok=True):
    calls, alerts = [], []
    dedupe = c.DedupeStore()
    holder = SimpleNamespace(
        _held_path=path, _deferred_lock=threading.Lock(), _deferred_thread=None, _idem_lock=threading.Lock(),
        _idem_accepted=set(), _send_attempts_path=TMP / "no_history.csv", ledger=led, intent_builder=builder,
        cfg=SimpleNamespace(wallet_admission=lambda wallet: None), dedupe=dedupe,
        audit=SimpleNamespace(append_reconciliation=lambda *a, **k: alerts.append(k)),
        sender=SimpleNamespace(send_if_allowed=lambda intent, reason: (calls.append(intent) or (sender_ok, "SENT" if sender_ok else "NOT_READY")),
            _persisted_exchange_positions=lambda: ({}, truth_reason)),  # exchange truth lives on the sender, as in production
        _append_send_terminal=lambda *a, **k: None,
        _start_held_entry_thread=lambda: None,
        _TRUTH_UNREADABLE_MARKERS=M._TRUTH_UNREADABLE_MARKERS,
    )
    holder._guard_key = M._guard_key  # a static method: no binding
    for name in ("_hold_built_entry", "_hold_flip_open_leg", "_is_unreadable_truth_open", "_persist_held_entries",
                 "_persist_held_entries_strict", "_load_held_entries", "_retry_held_entries", "_flip_open_ready",
                 "_flip_close_settled", "_resize_flip_open", "_alert_flip_open_held", "_release_failed_flip_hold"):
        setattr(holder, name, types.MethodType(getattr(M, name), holder))
    holder.__dict__["_FLIP_OPEN_NOTE"] = M._FLIP_OPEN_NOTE
    return holder, calls, alerts


class SettlementGatesReadiness(unittest.TestCase):
    def test_close_sent_but_not_settled_keeps_open_held(self):
        led, builder = world(-1.0)  # the sleeve is still SHORT: the close has not been booked
        h, calls, _alerts = make_holder(TMP / "unsettled.json", led, builder)
        h._hold_flip_open_leg(blocked_open_intent(open_fill()), -1, "close-intent")
        h._retry_held_entries()
        self.assertEqual(calls, [], "held flip open sent before the close settled")
        self.assertIn("res-open-intent", h._held_entries)

    def test_settled_close_is_ready(self):
        # 10 Dec ruling: a missing reservation is NOT settlement proof. The close must carry a durable settlement record
        # for its own intent (reserved, then booked in full) AND the sleeve must have left the pre-flip SHORT side.
        led, builder = world(0.0)
        led.reserve_close("sleeve-settle", "close-intent", 1.0, 1.0)
        led.settle_close("close-intent", booked=1.0)
        h, calls, _alerts = make_holder(TMP / "settled.json", led, builder)
        h._hold_flip_open_leg(blocked_open_intent(open_fill()), -1, "close-intent")
        h._retry_held_entries()
        self.assertEqual(len(calls), 1, "settled close did not release the held flip open")

    def test_sleeve_crossed_but_own_close_still_reserved_keeps_open_held(self):
        """Per-intent proof: the sleeve has crossed, but the flip's own close is still reserved (unbooked). Held."""
        led, builder = world(0.0)
        led.reserve_close("sleeve-x", "close-intent", 1.0, 1.0)
        try:
            h, calls, _alerts = make_holder(TMP / "reserved.json", led, builder)
            h._hold_flip_open_leg(blocked_open_intent(open_fill()), -1, "close-intent")
            h._retry_held_entries()
            self.assertEqual(calls, [], "flip open released while its own close is still reserved")
        finally:
            led.settle_close("close-intent", final_size=0.0)  # shared world file: leave no reservation behind

    def test_unknown_pre_flip_side_fails_closed(self):
        led, builder = world(0.0)
        h, calls, _alerts = make_holder(TMP / "unknown_side.json", led, builder)
        h._hold_flip_open_leg(blocked_open_intent(open_fill()), 0, "close-intent")  # no pre-flip side recorded
        h._retry_held_entries()
        self.assertEqual(calls, [], "settlement assumed without a recorded pre-flip side")


class StaleZeroSizeIsResized(unittest.TestCase):
    def test_send_uses_live_size_not_the_recorded_zero(self):
        led, builder = world(0.0)
        h, calls, _alerts = make_holder(TMP / "resize.json", led, builder)
        h._hold_flip_open_leg(blocked_open_intent(open_fill()), -1, "close-intent")
        h._retry_held_entries()
        self.assertEqual(len(calls), 1)
        self.assertGreater(calls[0].copy_size, 0.0, "a zero recorded size was sent")
        self.assertAlmostEqual(calls[0].copy_size, 2.0, places=6)
        self.assertEqual(c.classify_send_lifecycle(calls[0]), "ENTRY")

    def test_zero_fresh_size_keeps_it_held(self):
        led, _builder = world(0.0)
        zero = SimpleNamespace(build=lambda fill, reason="": blocked_open_intent(fill))
        h, calls, _alerts = make_holder(TMP / "zero_fresh.json", led, zero)
        h._hold_flip_open_leg(blocked_open_intent(open_fill()), -1, "close-intent")
        h._retry_held_entries()
        self.assertEqual(calls, [], "a zero fresh size was sent")
        self.assertIn("res-open-intent", h._held_entries)


class FailedWriteClearsLatch(unittest.TestCase):
    def test_merged_fills_are_offered_again_after_failed_write(self):
        led, builder = world(0.0)
        h, _calls, _alerts = make_holder(TMP / "latch.json", led, builder)
        parent, merged = "res-parent", "res-merged"
        self.assertTrue(h.dedupe.accept_leader(parent))
        self.assertTrue(h.dedupe.accept_leader(merged))
        h._release_failed_flip_hold(parent, [parent, merged], open_fill())
        self.assertTrue(h.dedupe.accept_leader(parent), "parent fill latched after a failed durable write")
        self.assertTrue(h.dedupe.accept_leader(merged), "merged fill latched after a failed durable write")

    def test_split_branch_releases_every_merged_fill_on_failure(self):
        src = (HERE / "HL_Live_Copy_Service_Core.py").read_text(encoding="utf-8")
        at = src.index("if len(intents) > 1 and self._is_unreadable_truth_open(intent):")
        body = src[at:src.index("intents = intents[:-1]", at)]
        self.assertIn("self._release_failed_flip_hold(", body, "failure path does not clear the dedupe latch")
        self.assertIn("merged_ids", body, "failure path releases only the parent fill, not the merged fills")


if __name__ == "__main__":
    unittest.main(verbosity=2)
