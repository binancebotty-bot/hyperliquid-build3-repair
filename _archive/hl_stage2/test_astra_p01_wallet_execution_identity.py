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

    def test_mixed_tid_observations_do_not_create_executable_aliases(self):
        # Same raw execution observation except for the absent TID. A second
        # valid TID has identical wallet/hash/OID/time/price/size/side.
        for missing_first in (False, True):
            for restart_between in (False, True):
                with self.subTest(missing_first=missing_first,
                                  restart_between=restart_between), tempfile.TemporaryDirectory() as d:
                    directory = Path(d)
                    raw = dict(fill(W, 101, "WS_CAPTURED").raw)
                    raw.pop("tid")
                    sends, intents, issues = [], [], []

                    def new_core():
                        core = self.core(directory, sends)
                        core.audit.append_order_intent = lambda intent: intents.append(
                            intent.fill.leader_fill_id)
                        return core

                    def offer(core, tid, source):
                        payload = dict(raw)
                        if tid is not None:
                            payload["tid"] = tid
                        item = c.LeaderFillIngestor.parse_fill(W, payload, source, native_transport=True)
                        self.assertIsNotNone(item)
                        core._process_leader_fill_inner(item)

                    key1 = c.LeaderFillIngestor.execution_key(W, dict(raw, tid=101))
                    key2 = c.LeaderFillIngestor.execution_key(W, dict(raw, tid=102))
                    legacy = c.LeaderFillIngestor.legacy_leader_fill_id(W, raw)
                    self.assertTrue(key1 and key2 and key1 != key2)
                    self.assertNotIn(legacy, (key1, key2))
                    core = new_core()
                    first, second = (None, 101) if missing_first else (101, None)
                    offer(core, first, "WS_CAPTURED")
                    expected = [] if missing_first else [(W, key1)]
                    if sends != expected or intents != [k for _, k in expected]:
                        issues.append(("first observation", list(sends), list(intents)))
                    if legacy in core.dedupe.processed:
                        issues.append(("legacy alias processed", legacy))
                    core.dedupe.flush_jsonl()
                    if restart_between:
                        core = new_core()
                        if legacy in core.dedupe.processed:
                            issues.append(("legacy alias persisted", legacy))
                    offer(core, second, "POLL")
                    if sends != [(W, key1)] or intents != [key1]:
                        issues.append(("mixed pair", list(sends), list(intents)))
                    # Do not infer that a matching hash/OID/size is an alias
                    # of either canonical execution; the second TID must progress.
                    offer(core, 102, "POLL")
                    expected = [(W, key1), (W, key2)]
                    if sends != expected or intents != [key1, key2]:
                        issues.append(("distinct TID progress", list(sends), list(intents)))
                    core.dedupe.flush_jsonl()
                    core = new_core()
                    if not {key1, key2} <= core.dedupe.processed or legacy in core.dedupe.processed:
                        issues.append(("durable executable identities",
                                       sorted(core.dedupe.processed)))
                    for tid in (None, "00101", 102, None):
                        offer(core, tid, "POLL")
                    if sends != expected or intents != [key1, key2]:
                        issues.append(("restart replay", list(sends), list(intents)))
                    self.assertEqual(issues, [])

    def test_unidentified_feed_is_durably_held_before_queue_or_alias_dedupe(self):
        with tempfile.TemporaryDirectory() as d:
            directory = Path(d)
            raw = dict(fill(W, 101, "WS_CAPTURED").raw)
            raw.pop("tid")
            sent = []
            candidate = c.LeaderFillIngestor.parse_fill(W, raw, "WS_CAPTURED", native_transport=True)
            self.assertTrue(candidate.native_identity_missing)
            self.assertEqual(candidate.leader_fill_id, "")
            core = self.core(directory, sent)
            with patch.object(c, "atomic_write_json", side_effect=OSError("full disk")):
                with self.assertRaisesRegex(OSError, "full disk"):
                    core._dispatch_fill(candidate)
            self.assertTrue(core._dispatch_fill(candidate))  # durable custody instead of actual queue
            self.assertEqual(core._idem_accepted, set())
            self.assertEqual(core.dedupe.processed, set())
            self.assertFalse(sent)
            restarted = self.core(directory, sent)
            self.assertTrue(restarted._dispatch_fill(candidate))
            records = list((directory / "unidentified_leader_observations").glob("*.json"))
            self.assertEqual(len(records), 1)
            self.assertEqual(c.load_json(records[0], {})["raw"], raw)
            self.assertFalse(list((directory / "legacy_leader_execution_quarantine").glob("*.json")))
            self.assertEqual(c.LeaderFillIngestor.parse_fill(W, raw, "REBUILD").leader_fill_id, "batchH")

    def test_csv_historical_transport_keeps_recorded_source_and_legacy_identity(self):
        import csv
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "history.csv"
            raw = dict(fill(W, 101, "WS_CAPTURED").raw)
            raw.pop("tid")
            rows = [dict(raw, user=W, recording_method=source)
                    for source in ("WS_CAPTURED", "WS_SNAPSHOT", "POLL", "REBUILD", "REPLAY")]
            with path.open("w", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            result = c.LeaderFillIngestor().read_from_csv(path, [W])
            self.assertEqual([f.source for f in result], [row["recording_method"] for row in rows])
            self.assertEqual([f.leader_fill_id for f in result], ["batchH"] * len(rows))
            self.assertFalse(any(f.native_identity_missing for f in result))

    def test_native_ws_quarantine_ignores_only_injected_observation_metadata(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            directory = Path(d)
            raw = dict(fill(W, 101, "WS_CAPTURED").raw)
            raw.pop("tid")
            # Keys supplied by the actual vendor payload must survive even if names match local instrumentation.
            raw.update(_stamps={"vendor": 1}, ws_received_ms="vendor", _ws_received_ms="vendor-fallback")
            payload = json.dumps({"channel": "userFills", "data": {"user": W, "fills": [raw]}})
            for tick in (100000, 200000):
                ws = c.WSManager([W], c.LeaderFillIngestor())
                with patch.object(c, "utc_now_ms", return_value=tick):
                    ws._on_message(payload)
                    observed = ws.drain()[0]
                    self.assertTrue(observed.native_identity_missing)
                    self.assertEqual(observed.ws_received_ms, tick)
                    self.core(directory, [])._process_leader_fill_inner(observed)
            records = list((directory / "unidentified_leader_observations").glob("*.json"))
            self.assertEqual(len(records), 1)
            self.assertEqual(c.load_json(records[0], {})["raw"], raw)

    def test_real_rest_adapter_marks_missing_tid_and_preserves_later_known_ids(self):
        raw = dict(fill(W, 101, "POLL").raw)
        missing = {key: value for key, value in raw.items() if key != "tid"}
        with patch.object(c, "requests", SimpleNamespace(post=lambda *_a, **_kw: SimpleNamespace(
                json=lambda: [missing, raw, dict(raw, tid=102)]))):
            rows, status = c.LeaderFillIngestor().poll_hyperliquid_fills(W, raw["time"] - 1, raw["time"] + 1)
        self.assertEqual(status, "POLL_OK")
        self.assertEqual([f.native_identity_missing for f in rows], [True, False, False])
        self.assertEqual([f.leader_fill_id for f in rows],
                         ["", f"hl-execution:{W}:101", f"hl-execution:{W}:102"])
        with tempfile.TemporaryDirectory() as d:
            core = self.core(Path(d), [])
            core.dedupe.set_enable_times({W: raw["time"] + 1})
            self.assertEqual(core._process_leader_fill_inner(rows[0])[1], "PRE_START_HISTORY_SILENT")
            self.assertFalse(core.dedupe.processed)
            self.assertFalse(list(Path(d).rglob("*.json")))

    def test_no_tid_legacy_rebuild_identity_is_unchanged(self):
        self.assertEqual(fill(W, None, "REBUILD").leader_fill_id, "batchH")


if __name__ == "__main__":
    unittest.main()
