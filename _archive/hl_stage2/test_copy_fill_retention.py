"""Standard-library regression tests for durable copy-fill poll recovery."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("HL_LIVE_ENV_FILE", "/nonexistent")
os.environ.setdefault("HL_LIVE_WS_ENABLED", "0")
os.environ.setdefault("HL_LIVE_LIQ_PARITY", "0")
os.environ.setdefault("HL_LEADER_NETWORK", "testnet")
os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as c  # noqa: E402


class ClaimAudit:
    def append_live_fill(self, row):
        pass

    def append_reconciliation(self, *args, **kwargs):
        pass


class CursorFixture:
    """A realistic fixture: once its cursor passes a row, later pages omit it."""

    def __init__(self, fill):
        self.fill = fill
        self.starts = []

    def poll(self, _wallet, start_ms, _end_ms, **_kwargs):
        self.starts.append(start_ms)
        rows = [self.fill] if self.fill["timestamp_ms"] >= start_ms else []
        return rows, "COPY_ACCOUNT_POLLED"


def make_core(tmp_path, ingestor, now_ms):
    wallet = "0x06ee56c1682ee8a6b504a0ebef23ec27766449e0"
    ledger = c.ManualLedger(path=tmp_path / "ledger.json")
    audit = ClaimAudit()
    matcher = c.CopyFillMatcher(ledger, audit)
    dedupe = c.DedupeStore()
    matcher.on_complete = dedupe.confirm_copy
    matcher.on_retry = dedupe.release_copy
    fill = c.LeaderFill("leader-fill", wallet, "BTC", "BUY", 100.0, 1.0,
                        now_ms - 100, "TEST", 0, {})
    intent = c.Intent("intent-1", fill, "BUY", 1.0, 100.0, "ON", "fixed",
                      "ENTRY_ALLOWED", "ENTRY", ledger.sleeve_id(wallet, "BTC"),
                      "", "FLAT", 0.0, 0.0, False, False)
    core = c.LiveCopyCore.__new__(c.LiveCopyCore)
    core.ledger = ledger
    core.audit = audit
    core.dedupe = dedupe
    core.matcher = matcher
    core.intents_by_id = {intent.intent_id: intent}
    core.copy_ingestor = ingestor
    core.reconciler = SimpleNamespace(fetch_snapshot=lambda: ({}, "SNAPSHOT_UNAVAILABLE"),
                                      audit_orphan_attribution=lambda _snapshot: None)
    core._copy_poll_lock = threading.Lock()
    core._send_lock = threading.RLock()
    core._copy_ingest_lock = threading.RLock()
    core._snapshot_lock = threading.Lock()
    core._last_copy_sweep = 0.0
    core._copy_last = {}
    dedupe.copy_account_baseline_set = True
    return core, ledger


class CopyFillRetentionTests(unittest.TestCase):
    def test_retry_survives_cursor_advance_and_process_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now_ms = 1_800_000_000_000
            fill = {"hash": "cursor-fixture", "tid": 1, "intent_id": "intent-1",
                    "coin": "BTC", "side": "BUY", "price": 100.0, "size": 0.25,
                    "timestamp_ms": now_ms - 100}
            fixture = CursorFixture(fill)
            first, first_ledger = make_core(root, SimpleNamespace(poll_copy_account_fills=fixture.poll), now_ms)
            poll_state = root / "copy-poll.json"
            runtime_state = root / "core-runtime.json"
            first.matcher.audit = first.audit

            with patch.object(c, "COPY_POLL_STATE_FILE", poll_state), \
                 patch.object(c, "CORE_RUNTIME_STATE_FILE", runtime_state), \
                 patch.object(c, "AUDIT_DIR", root), \
                 patch.object(c, "POLL_OVERLAP_MS", 10), \
                 patch.object(c, "utc_now_ms", return_value=now_ms), \
                 patch.object(c, "update_xyz_position_state_from_fills", lambda *_args: None):
                real_open = c.os.open
                failed = False

                def fail_claim_once(path, flags, *args, **kwargs):
                    nonlocal failed
                    if not failed and "copy_fill_claims" in str(path):
                        failed = True
                        raise OSError("transient claim storage failure")
                    return real_open(path, flags, *args, **kwargs)

                with patch.object(c.os, "open", fail_claim_once):
                    first.copy_poll_once()

                self.assertEqual(first_ledger.sleeve(
                    "0x06ee56c1682ee8a6b504a0ebef23ec27766449e0", "BTC")["signed_size"], 0.0)
                self.assertEqual(c.load_json(poll_state, {})["last_copy_poll_ms"], now_ms)

                # The provider correctly returns no row now: its timestamp is behind the cursor window.
                second, second_ledger = make_core(root, SimpleNamespace(poll_copy_account_fills=fixture.poll), now_ms)
                second.matcher.audit = second.audit
                second.copy_poll_once()

            self.assertEqual(fixture.starts[0], 0)
            self.assertGreater(fixture.starts[1], fill["timestamp_ms"])
            self.assertEqual(second_ledger.sleeve(
                "0x06ee56c1682ee8a6b504a0ebef23ec27766449e0", "BTC")["signed_size"], 0.25)
            copy_id = c.CopyAccountIngestor.copy_fill_id(fill)
            self.assertTrue((root / "copy_fill_claims" /
                             (c._safe_marker_name(copy_id) + ".done")).exists())

    def test_claim_owner_token_prevents_another_owner_from_committing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(c, "AUDIT_DIR", root):
                self.assertTrue(c._claim_copy_fill_process_marker("owner-token-fill"))
                marker = root / "copy_fill_claims" / "owner-token-fill.claim"
                token_lines = [line for line in marker.read_text(encoding="utf-8").splitlines()
                               if line.startswith("owner_token=")]
                self.assertEqual(len(token_lines), 1)
                token = token_lines[0].split("=", 1)[1]
                self.assertTrue(token)
                self.assertFalse(c.commit_copy_fill_process_marker("owner-token-fill", "stale-owner"))
                self.assertFalse(marker.with_suffix(".done").exists())
                self.assertTrue(c.commit_copy_fill_process_marker("owner-token-fill", token))
                self.assertTrue(marker.with_suffix(".done").exists())


if __name__ == "__main__":
    unittest.main()
