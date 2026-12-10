"""Regression coverage for held close settlement recovery."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.environ.setdefault("HL_LIVE_ENV_FILE", str(HERE / "missing.env"))
os.environ["HL_LEADER_NETWORK"] = "testnet"
os.environ["HL_FOLLOWER_NETWORK"] = "testnet"
sys.path.insert(0, str(HERE))

import HL_Live_Copy_Service_Core as core  # noqa: E402


class SettleProducerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="settle_producers_")
        self.ledger = core.ManualLedger(Path(self.tmp.name) / "ledger.json")
        self.gateway = object.__new__(core.SenderGateway)
        self.gateway.ledger = self.ledger

    def tearDown(self):
        self.tmp.cleanup()

    def test_same_intent_reserve_does_not_replace_held_row(self):
        self.assertEqual(self.ledger.reserve_close("wallet|BTC", "same", 1.0, 1.0), 1.0)
        self.ledger.settle_close("same", booked=0.2, hold=True)
        before = dict(self.ledger._close_reserved()["same"])

        self.assertEqual(self.ledger.reserve_close("wallet|BTC", "same", 0.5, 1.0), 0.0)

        self.assertEqual(self.ledger._close_reserved()["same"], before)
        self.assertAlmostEqual(self.ledger.reserve_close("wallet|BTC", "next", 1.0, 1.0), 0.2)

    def test_order_status_accepts_cloid_lookup(self):
        seen = []

        class FakeXnet:
            def post_many(self, _fetcher, payloads, *_args):
                seen.extend(payloads)
                return [{"ok": True, "data": {"order": {"order": {
                    "status": "open", "origSz": "1", "sz": "1"
                }}}}]

        old_xnet = core._XNET
        core._XNET = FakeXnet()
        try:
            result = self.gateway._close_reservation_order_status("0x" + "a" * 32)
        finally:
            core._XNET = old_xnet

        self.assertEqual(seen[0]["oid"], "0x" + "a" * 32)
        self.assertEqual(result["state"], "open")

    def test_open_order_absence_does_not_prove_no_fill(self):
        old_xnet = core._XNET
        old_dexes = core._follower_dex_names

        class FakeXnet:
            def post_many(self, _fetcher, payloads, *_args):
                return [{"ok": True, "data": []} for _ in payloads]

        core._XNET = FakeXnet()
        core._follower_dex_names = lambda: set()
        try:
            result = self.gateway._close_order_absence_all_scopes("42")
        finally:
            core._XNET = old_xnet
            core._follower_dex_names = old_dexes

        self.assertEqual(result["state"], "absent")
        self.assertNotIn("no_fill_proved", result)

    def test_held_reservation_recovery_respects_batch_limit(self):
        for i in range(5):
            intent_id = f"held-{i}"
            self.ledger.reserve_close("wallet|BTC", intent_id, 0.2, 1.0)
            self.ledger.settle_close(intent_id, hold=True)
        seen = []
        self.gateway._close_reservation_order_status = lambda oid="", cloid="": seen.append(oid or cloid) or {
            "state": "open", "filled_size": 0.0
        }
        old_reader = core.read_csv_tail_rows
        core.read_csv_tail_rows = lambda _path, _tail: [
            {"intent_id": f"held-{i}", "created_at_ms": str(i + 1),
             "exchange_order_id": "", "cloid": f"cloid-{i}"}
            for i in range(5)
        ]
        try:
            result = self.gateway.recover_held_close_reservations(limit=2)
        finally:
            core.read_csv_tail_rows = old_reader

        self.assertEqual(result["attempted"], 2)
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen, ["cloid-0", "cloid-1"])

    def test_duplicate_no_send_preserves_original_held_reservation(self):
        self.ledger.reserve_close("wallet|BTC", "held", 0.5, 1.0)
        self.ledger.settle_close("held", hold=True)
        owner = type("Owner", (), {"ledger": self.ledger})()
        wrapped = core._settles_close_reservation(
            lambda *_args: (False, "SEND_NOT_ATTEMPTED", {"exchange_called": False})
        )

        wrapped(owner, type("Intent", (), {"intent_id": "held"})())

        self.assertTrue(self.ledger._close_reserved()["held"]["hold"])
        self.assertEqual(self.ledger.reserve_close("wallet|BTC", "next", 1.0, 1.0), 0.5)

    def test_legacy_no_oid_row_outside_tail_recovers_by_cloid(self):
        self.ledger.reserve_close("wallet|BTC", "legacy-held", 0.5, 1.0)
        self.ledger.settle_close("legacy-held", hold=True)
        seen = []
        self.gateway._close_reservation_order_status = lambda oid="", cloid="": seen.append((oid, cloid)) or {
            "state": "absent", "filled_size": 0.0, "no_fill_proved": True
        }
        old_tail_reader = core.read_csv_tail_rows
        old_full_reader = core.read_csv_rows
        core.read_csv_tail_rows = lambda *_args: []
        core.read_csv_rows = lambda _path: [
            {"intent_id": "legacy-held", "created_at_ms": "1", "exchange_order_id": "", "cloid": "legacy-cloid"},
            {"intent_id": "legacy-held", "created_at_ms": "2", "exchange_order_id": "", "cloid": ""},
        ]
        try:
            result = self.gateway.recover_held_close_reservations(limit=1)
        finally:
            core.read_csv_tail_rows = old_tail_reader
            core.read_csv_rows = old_full_reader

        self.assertEqual(result, {"attempted": 1, "resolved": 1})
        self.assertEqual(seen, [("", "legacy-cloid")])
        self.assertNotIn("legacy-held", self.ledger._close_reserved())

    def test_absence_without_terminal_proof_keeps_held_reservation(self):
        self.ledger.reserve_close("wallet|BTC", "held", 0.5, 1.0)
        self.ledger.settle_close("held", hold=True)
        self.gateway._close_reservation_order_status = lambda _oid="", _cloid="": {
            "state": "absent", "filled_size": 0.0
        }
        old_reader = core.read_csv_tail_rows
        core.read_csv_tail_rows = lambda _path, _tail: [
            {"intent_id": "held", "created_at_ms": "1", "exchange_order_id": "", "cloid": "cloid-held"}
        ]
        try:
            result = self.gateway.recover_held_close_reservations(limit=1)
        finally:
            core.read_csv_tail_rows = old_reader

        self.assertEqual(result, {"attempted": 1, "resolved": 0})
        self.assertTrue(self.ledger._close_reserved()["held"]["hold"])


if __name__ == "__main__":
    unittest.main()
