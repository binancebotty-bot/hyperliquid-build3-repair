"""Offline identity-scope witness: no launch, credentials or exchange calls."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_core_crash_recovery_real_dedupe import c, make_core, W

OTHER = "0x" + "a" * 40 if W != "0x" + "a" * 40 else "0x" + "b" * 40


def fill(wallet, tid, source):
    item = c.LeaderFillIngestor.parse_fill(wallet, {
        "coin": "BTC", "side": "B", "dir": "Open Long", "startPosition": "4",
        "px": "100", "sz": "6", "time": c.utc_now_ms(),
        "hash": "batchH", "oid": 5, "tid": tid,
    }, source)
    assert item is not None
    return item


class WalletExecutionIdentity(unittest.TestCase):
    def core(self, directory, sends):
        core = make_core(directory, sends)
        del core._guard_key  # actual guard implementation
        # Capture identifiers at the existing fake sender, never an exchange client.
        core.sender.send_if_allowed = lambda intent, _r: (
            sends.append((intent.fill.leader_wallet, intent.fill.leader_fill_id))
            or (False, "BLOCKED_TEST")
        )
        return core

    def test_shared_batch_distinct_trade_ids_and_wallets_survive_replays(self):
        for first, replay in (("WS_CAPTURED", "POLL"), ("POLL", "WS_CAPTURED")):
            with self.subTest(first=first), tempfile.TemporaryDirectory() as d:
                a = fill(W, 101, first)
                b = fill(W, 102, first)
                other = fill(OTHER, 101, first)
                sends = []
                core = self.core(Path(d), sends)
                for executed in (a, b, other):
                    core._process_leader_fill_inner(executed)
                self.assertEqual(sends, [(f.leader_wallet, f.leader_fill_id) for f in (a, b, other)])
                repeated = fill(W.upper(), "00101", replay)
                self.assertEqual(repeated.leader_fill_id, a.leader_fill_id)
                self.assertEqual(core._process_leader_fill_inner(repeated)[1], "DUPLICATE_BLOCKED")
                core.dedupe.flush_jsonl()
                restarted = self.core(Path(d), sends)
                self.assertTrue({f.leader_fill_id for f in (a, b, other)} <= restarted.dedupe.processed)
                self.assertEqual(restarted._process_leader_fill_inner(repeated)[1], "DEDUPED")
                self.assertEqual(len(sends), 3)

    def test_same_execution_is_not_weighted_twice_in_one_batch(self):
        a = fill(W, 101, "WS_CAPTURED")
        replay = fill(W, "101", "POLL")
        other_in_batch = fill(W, 102, "POLL")
        self.assertEqual(c.LiveCopyCore._distinct_execution_fills((a, replay, other_in_batch)),
                         [a, other_in_batch])

    def test_legacy_hash_only_ambiguity_does_not_guess_or_send(self):
        with tempfile.TemporaryDirectory() as d:
            for history in ("processed", "attempt"):
                with self.subTest(history=history):
                    sends = []
                    core = self.core(Path(d), sends)
                    if history == "processed":
                        core.dedupe.processed.add("batchH")
                    else:
                        core._idem_accepted.add("batchH")
                    rows = []
                    core.audit.append_reconciliation = lambda *a, **kw: rows.append((a, kw))
                    core.sender.cancel_resting_entries_against = lambda _f: self.fail("cancelled before reconciliation")
                    for tid in (101, 102, 101):
                        f = fill(W, tid, "POLL")
                        self.assertEqual(core._process_leader_fill_inner(f)[1], "LEGACY_LEADER_ID_REVIEW_REQUIRED")
                        self.assertNotIn(f.leader_fill_id, core.dedupe.processed)
                    self.assertEqual(len(rows), 2)
                    self.assertEqual([a[1] for a, _kw in rows], ["LEGACY_LEADER_ID_REVIEW_REQUIRED"] * 2)
                    self.assertFalse(sends)

    def test_quarantine_survives_restart_without_pinning_partial_poll(self):
        now = c.utc_now_ms()
        start = now - 120_000
        # An exact ambiguous first row, 1999 handled rows, and one healthy execution on the next page.
        data = [dict(coin="BTC", side="B", px="100", sz="6", time=start + i * 30,
                     tid=i + 1, hash="old-batch" if i == 0 else f"fresh-{i}") for i in range(2001)]
        starts = []
        def fake_post(_url, json, timeout):
            self.assertEqual(json["type"], "userFillsByTime")
            starts.append(json["startTime"])
            return SimpleNamespace(json=lambda: [r for r in data if json["startTime"] <= r["time"] <= json["endTime"]][:2000])

        class NoIo:
            def __getattr__(self, name): return lambda *a, **kw: None

        cfg = SimpleNamespace(
            stream_wallets=lambda: [W], active_wallets=lambda: [W],
            enabled_at_ms=lambda _w: start,
            wallet_mode=lambda _w: "ON", wallet_mode_counts=lambda: {},
            master_real_orders_enabled=False, send_block_reason="", send_mode="OFF",
        )
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            served = []
            def new_core():
                core = self.core(directory, [])
                core.state_writer = NoIo()
                core.ws = SimpleNamespace(drain=lambda: [], write_health=lambda: {})
                core.ingestor = c.LeaderFillIngestor()
                core._held_read_cursor = {}
                core.sender = NoIo()
                core.sender.sender_key_invalid = False
                core._daily_loss_block = core._scope_sweep_block = core._builder_dex_list_block = lambda: ""
                core._leader_poll_due = lambda: True
                core._poll_trace = lambda _r: None
                core.leader_cursor_next = lambda w, proposed: proposed  # no queued/in-flight workers in this fixture
                core.async_dispatch = False
                core.hot_send_workers = 0
                core.hot_backlog = lambda: 0
                core._plan_batch = lambda batch: batch
                core._process_leader_fill = lambda item, *_: served.append(item.leader_fill_id)
                core._idem_accepted.update(c.LeaderFillIngestor.stable_leader_fill_id(W, r) for r in data[1:2000])
                return core

            state = directory / "runtime.json"
            with patch.multiple(c, ConfigManager=lambda: cfg, CORE_RUNTIME_STATE_FILE=state,
                                _validated_truth_stale_reason=lambda: "", requests=SimpleNamespace(post=fake_post),
                                POLL_MAX_PAGES_PER_WALLET=1, _LIVE_INTEGRITY_WRITER=NoIo()):
                original = new_core()
                original._idem_accepted.add("old-batch")
                self.assertTrue(original.run_cycle(use_source_csv=False, poll_live=True).ok)
                self.assertFalse(served)
                for _ in range(2):
                    self.assertTrue(original.run_cycle(use_source_csv=False, poll_live=True).ok)
                self.assertGreater(starts[1], starts[0])
                healthy = c.LeaderFillIngestor.stable_leader_fill_id(W, data[-1])
                self.assertIn(healthy, served)
                records = list((directory / "legacy_leader_execution_quarantine").glob("*.json"))
                self.assertEqual(len(records), 1)
                evidence = c.load_json(records[0], {})
                self.assertEqual(evidence["raw"], data[0])
                self.assertEqual(evidence["legacy_leader_fill_id"], "old-batch")
                restarted = new_core()
                # The legacy alias is no longer in either index, but the exact unresolved record still blocks.
                replay = c.LeaderFillIngestor.parse_fill(W, evidence["raw"], "POLL")
                self.assertTrue(restarted._hold_legacy_identity(replay))
                self.assertNotIn(replay.leader_fill_id, served)
                # Independent canonical proof (normally supplied by a reconciliation) supersedes the legacy hold.
                restarted._idem_accepted.add(replay.leader_fill_id)
                self.assertFalse(restarted._hold_legacy_identity(replay))
                self.assertTrue(restarted._already_handled(replay))
                self.assertTrue(records[0].exists(), "retain reconciliation evidence")

    def test_quarantine_write_failure_cannot_send_or_claim_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            sends = []
            core = self.core(Path(d), sends)
            core._idem_accepted.add("batchH")
            f = fill(W, 101, "POLL")
            core.sender.cancel_resting_entries_against = lambda _f: self.fail("cancelled without durable quarantine")
            with patch.object(c, "atomic_write_json", side_effect=OSError("disk full")):
                with self.assertRaisesRegex(OSError, "disk full"):
                    core._process_leader_fill_inner(f)
            self.assertEqual(sends, [])
            self.assertNotIn(f.leader_fill_id, core.dedupe.processed)
            self.assertFalse(list(Path(d).rglob("*.json")))

    def test_no_tid_legacy_rebuild_identity_is_unchanged(self):
        self.assertEqual(fill(W, None, "REBUILD").leader_fill_id, "batchH")


if __name__ == "__main__":
    unittest.main()
