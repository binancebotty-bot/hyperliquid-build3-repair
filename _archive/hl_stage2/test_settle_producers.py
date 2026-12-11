"""Regression coverage for held close settlement recovery.

Evidence rows are written by the real producer (SenderGateway.append_send_attempt) into a temp
send_attempts.csv, and read back by the real bounded tail reader. Only the exchange boundary (_XNET) is faked.
"""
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


class FakeXnet:
    """Exchange boundary: returns canned responses, one per payload."""

    def __init__(self, responses=None, seen=None):
        self.responses = responses
        self.seen = seen if seen is not None else []

    def post_many(self, _fetcher, payloads, *_args):
        self.seen.extend(payloads)
        if self.responses is not None:
            return self.responses(payloads)
        return [{"ok": True, "data": []} for _ in payloads]


def order_response(status, orig_sz, sz):
    order = {"status": status}
    if orig_sz is not None:
        order["origSz"] = orig_sz
    if sz is not None:
        order["sz"] = sz
    return lambda payloads: [{"ok": True, "data": {"order": {"order": order}}} for _ in payloads]


class SettleProducerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="settle_producers_")
        root = Path(self.tmp.name)
        self.ledger = core.ManualLedger(root / "ledger.json")
        self.gateway = object.__new__(core.SenderGateway)
        self.gateway.ledger = self.ledger
        self.writer = object.__new__(core.AuditLogWriter)
        self._old_sa_csv = core.SEND_ATTEMPTS_CSV
        self._old_xnet = core._XNET
        self._old_dexes = core._follower_dex_names
        self._old_tail = os.environ.get("HL_LIVE_INTEGRITY_TAIL_BYTES")
        core.SEND_ATTEMPTS_CSV = root / "send_attempts.csv"

    def tearDown(self):
        core.SEND_ATTEMPTS_CSV = self._old_sa_csv
        core._XNET = self._old_xnet
        core._follower_dex_names = self._old_dexes
        if self._old_tail is None:
            os.environ.pop("HL_LIVE_INTEGRITY_TAIL_BYTES", None)
        else:
            os.environ["HL_LIVE_INTEGRITY_TAIL_BYTES"] = self._old_tail
        self.tmp.cleanup()

    # --- real evidence producer -------------------------------------------------
    def write_send(self, intent_id, cloid="", oid="", created_ms=1):
        row = {"intent_id": intent_id, "created_at_ms": str(created_ms), "exchange_order_id": oid,
               "cloid": cloid, "status": "ORDER_SENT", "terminal_state": "ORDER_SENT"}
        core.AuditLogWriter.append_send_attempt(self.writer, row)  # the real send-attempt producer

    def hold(self, intent_id, size=0.5):
        self.ledger.reserve_close("wallet|BTC", intent_id, size, 1.0)
        self.ledger.settle_close(intent_id, hold=True)

    def test_same_intent_reserve_does_not_replace_held_row(self):
        self.assertEqual(self.ledger.reserve_close("wallet|BTC", "same", 1.0, 1.0), 1.0)
        self.ledger.settle_close("same", booked=0.2, hold=True)
        before = dict(self.ledger._close_reserved()["same"])

        self.assertEqual(self.ledger.reserve_close("wallet|BTC", "same", 0.5, 1.0), 0.0)

        self.assertEqual(self.ledger._close_reserved()["same"], before)
        self.assertAlmostEqual(self.ledger.reserve_close("wallet|BTC", "next", 1.0, 1.0), 0.2)

    def test_order_status_accepts_cloid_lookup(self):
        seen = []
        core._XNET = FakeXnet(order_response("open", "1", "1"), seen)
        result = self.gateway._close_reservation_order_status("0x" + "a" * 32)
        self.assertEqual(seen[0]["oid"], "0x" + "a" * 32)
        self.assertEqual(result["state"], "open")

    def test_open_order_absence_does_not_prove_no_fill(self):
        core._XNET = FakeXnet()
        core._follower_dex_names = lambda: set()
        result = self.gateway._close_order_absence_all_scopes("42")
        self.assertEqual(result["state"], "absent")
        self.assertNotIn("no_fill_proved", result)

    def test_held_reservation_recovery_respects_batch_limit(self):
        for i in range(5):
            self.hold(f"held-{i}", 0.2)
            self.write_send(f"held-{i}", cloid=f"cloid-{i}", created_ms=i + 1)
        seen = []
        core._XNET = FakeXnet(order_response("open", "1", "1"), seen)
        result = self.gateway.recover_held_close_reservations(limit=2)
        self.assertEqual(result["attempted"], 2)
        self.assertEqual([p["oid"] for p in seen], ["cloid-0", "cloid-1"])

    def test_duplicate_no_send_preserves_original_held_reservation(self):
        self.hold("held", 0.5)
        owner = type("Owner", (), {"ledger": self.ledger})()
        wrapped = core._settles_close_reservation(
            lambda *_args: (False, "SEND_NOT_ATTEMPTED", {"exchange_called": False})
        )
        wrapped(owner, type("Intent", (), {"intent_id": "held"})())
        self.assertTrue(self.ledger._close_reserved()["held"]["hold"])
        self.assertEqual(self.ledger.reserve_close("wallet|BTC", "next", 1.0, 1.0), 0.5)

    def test_legacy_no_id_row_outside_tail_is_not_full_scanned(self):
        # A held reservation whose only send row (no OID, no cloid) has rotated out of the bounded tail.
        # Recovery must not read the whole retained history before send; the reservation stays held.
        self.hold("legacy-held", 0.5)
        self.write_send("legacy-held", created_ms=1)
        for i in range(40):
            self.write_send(f"filler-{i}", cloid=f"f-{i}", created_ms=i + 2)
        os.environ["HL_LIVE_INTEGRITY_TAIL_BYTES"] = "600"
        seen = []
        core._XNET = FakeXnet(order_response("open", "1", "1"), seen)
        full_reads = []
        old_full = core.read_csv_rows
        core.read_csv_rows = lambda path: full_reads.append(path) or old_full(path)
        try:
            result = self.gateway.recover_held_close_reservations(limit=8)
        finally:
            core.read_csv_rows = old_full
        self.assertEqual(full_reads, [])
        self.assertEqual(result, {"attempted": 0, "resolved": 0})
        self.assertEqual(seen, [])
        self.assertTrue(self.ledger._close_reserved()["legacy-held"]["hold"])

    def test_absence_without_terminal_proof_keeps_held_reservation(self):
        self.hold("held", 0.5)
        self.write_send("held", cloid="cloid-held", created_ms=1)
        core._XNET = FakeXnet(order_response("unknownoid", None, None))
        core._follower_dex_names = lambda: set()
        result = self.gateway.recover_held_close_reservations(limit=1)
        self.assertEqual(result, {"attempted": 1, "resolved": 0})
        self.assertTrue(self.ledger._close_reserved()["held"]["hold"])

    # --- invalid numeric evidence must never release a reservation -------------
    def test_non_numeric_terminal_size_keeps_reservation(self):
        self.hold("held", 0.5)
        self.write_send("held", cloid="cloid-held", created_ms=1)
        core._XNET = FakeXnet(order_response("canceled", "bogus", "0"))
        result = self.gateway.recover_held_close_reservations(limit=1)
        self.assertEqual(result, {"attempted": 1, "resolved": 0})
        self.assertTrue(self.ledger._close_reserved()["held"]["hold"])

    def test_non_finite_open_size_keeps_reservation(self):
        self.hold("held", 0.5)
        self.write_send("held", cloid="cloid-held", created_ms=1)
        core._XNET = FakeXnet(order_response("open", "nan", "1"))
        with self.assertRaises(RuntimeError):
            self.gateway._close_reservation_order_status("", "cloid-held")
        result = self.gateway.recover_held_close_reservations(limit=1)
        self.assertEqual(result["resolved"], 0)
        self.assertTrue(self.ledger._close_reserved()["held"]["hold"])

    def test_valid_filled_order_still_releases_fill(self):
        self.hold("held", 0.5)
        self.write_send("held", cloid="cloid-held", created_ms=1)
        core._XNET = FakeXnet(order_response("filled", "1", "0.6"))
        result = self.gateway.recover_held_close_reservations(limit=1)
        self.assertEqual(result, {"attempted": 1, "resolved": 1})
        self.assertNotIn("hold", self.ledger._close_reserved().get("held", {}))

    # --- review 287c31a6: no send-path history read, background resolution, network-agnostic -------------
    def test_send_path_does_not_read_send_history(self):
        self.hold("held", 0.5)
        self.write_send("held", cloid="cloid-held", created_ms=1)
        reads = []
        old_tail, old_full = core.read_csv_tail_rows, core.read_csv_rows
        core.read_csv_tail_rows = lambda *a: reads.append("tail") or old_tail(*a)
        core.read_csv_rows = lambda *a: reads.append("full") or old_full(*a)
        kicked = []
        self.gateway._kick_close_reservation_recovery = lambda: kicked.append(1)
        wrapped = core._settles_close_reservation(lambda *_a: (True, "ORDER_SENT", {"exchange_called": True, "oid": "9"}))
        try:
            wrapped(self.gateway, type("Intent", (), {"intent_id": "other"})())
        finally:
            core.read_csv_tail_rows, core.read_csv_rows = old_tail, old_full
        self.assertEqual(reads, [])
        self.assertEqual(kicked, [1])

    def test_background_pass_resolves_held_row_outside_tail(self):
        self.hold("legacy-held", 0.5)
        self.write_send("legacy-held", cloid="legacy-cloid", created_ms=1)
        for i in range(40):
            self.write_send(f"filler-{i}", cloid=f"f-{i}", created_ms=i + 2)
        os.environ["HL_LIVE_INTEGRITY_TAIL_BYTES"] = "600"
        core._XNET = FakeXnet(order_response("filled", "1", "0.6"))
        self.assertEqual(self.gateway.recover_held_close_reservations(limit=8)["attempted"], 0)
        result = self.gateway.recover_held_close_reservations_full_history(limit=8)
        self.assertEqual(result["resolved"], 1)
        row = self.ledger._close_reserved()["legacy-held"]
        self.assertNotIn("hold", row)
        self.assertAlmostEqual(row["size"], 0.4)  # capped at the exchange's filled size, awaiting booking

    def test_held_row_without_any_evidence_is_reported_loudly(self):
        self.hold("orphan", 0.5)
        result = self.gateway.recover_held_close_reservations_full_history(limit=8)
        self.assertEqual(result["no_evidence"], 1)
        self.assertTrue(self.ledger._close_reserved()["orphan"]["hold"])

    def test_recovery_resolves_on_mainnet_too(self):
        self.hold("held", 0.5)
        self.write_send("held", cloid="cloid-held", created_ms=1)
        old_net = core.FOLLOWER_NETWORK
        core.FOLLOWER_NETWORK = "mainnet"
        core._XNET = FakeXnet(order_response("filled", "1", "0.6"))
        try:
            result = self.gateway.recover_held_close_reservations(limit=1)
        finally:
            core.FOLLOWER_NETWORK = old_net
        self.assertEqual(result, {"attempted": 1, "resolved": 1})

    def test_kick_runs_one_background_pass_off_thread(self):
        self.hold("held", 0.5)
        self.write_send("held", cloid="cloid-held", created_ms=1)
        core._XNET = FakeXnet(order_response("filled", "1", "0.6"))
        self.gateway._kick_close_reservation_recovery()
        self.gateway.__dict__["_close_recovery_thread"].join(10)
        self.assertNotIn("hold", self.ledger._close_reserved()["held"])

    # --- integration review (PR #8 comment 7574053510) -------------------------------------------------
    def test_reconciler_absence_without_no_fill_proof_keeps_reservation(self):
        self.ledger.reserve_close("wallet|BTC", "att", 0.5, 1.0)
        self.ledger._close_reserved()["att"]["attempts"] = [{"status": "ORDER_UNKNOWN", "cloid": "cloid-att"}]
        core._XNET = FakeXnet(lambda payloads: [
            {"ok": True, "data": {"status": "unknownOid"}} if p["type"] == "orderStatus" else {"ok": True, "data": []}
            for p in payloads])
        core._follower_dex_names = lambda: set()
        self.gateway._reconcile_close_reservations("wallet|BTC")
        self.assertIn("att", self.ledger._close_reserved())

    def test_close_sizing_path_does_not_run_reconcile(self):
        calls = []
        self.gateway._reconcile_close_reservations = lambda sleeve, *a, **k: calls.append(sleeve)
        intent = type("I", (), {"intent_id": "x", "sleeve_id": "wallet|BTC", "copy_side": "SELL"})()
        self.gateway._cap_close_wire_size(intent, 1.0, None, owned=1.0)
        self.assertEqual(calls, [])

    def test_background_pass_reads_rotated_segments(self):
        import csv
        self.hold("rotated-held", 0.5)
        rotated = core.SEND_ATTEMPTS_CSV.parent / "send_attempts.20261209.1.csv"
        with rotated.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=core.SEND_ATTEMPT_FIELDS)
            w.writeheader()
            w.writerow({**{f: "" for f in core.SEND_ATTEMPT_FIELDS}, "intent_id": "rotated-held",
                        "created_at_ms": "1", "cloid": "cloid-rot", "status": "ORDER_SENT"})
        self.write_send("current-only", cloid="cloid-cur", created_ms=2)
        core._XNET = FakeXnet(order_response("filled", "1", "0.6"))
        result = self.gateway.recover_held_close_reservations_full_history(limit=8)
        self.assertEqual(result["resolved"], 1)
        self.assertEqual(result["no_evidence"], 0)


if __name__ == "__main__":
    unittest.main()
