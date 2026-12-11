"""Offline regression: a flip waits for its OWN transferred close remainder.

Pinned target: 29774e98daabbddf6166f388817270e566954943.
Run in an authorized isolated test tree only:
python -m pytest -q -p no:cacheprovider test_flip_transferred_remainder_lineage_20261211.py
The caller and ledger are real; exchange responses, attribution and truth are stubs.
Synthetic audit rows provide identity context, not evidence of a wire submission.
This exercises the ledger/held-drainer gate, not full recovery producer or matcher.
"""
import csv
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _test_isolation  # noqa: F401
import test_flip_close_gate_20261211 as harness

c = harness.c
W = harness.W


class TransferredRemainderLineage(unittest.TestCase):
    def _exercise(self, scenario):
        with tempfile.TemporaryDirectory(prefix="flip_remainder_") as tmp:
            root = Path(tmp)
            held_path = root / "held.json"
            ledger_path = root / "ledger.json"
            orders = root / "order_intents.csv"
            attempts = root / "send_attempts.csv"
            recon = root / "reconciliation.csv"
            with patch.multiple(c, ORDER_INTENTS_CSV=orders,
                                SEND_ATTEMPTS_CSV=attempts,
                                RECONCILIATION_CSV=recon):
                self._scenario(root, held_path, ledger_path, orders,
                               attempts, scenario)

    def _scenario(self, root, held_path, ledger_path, orders, attempts,
                  scenario):
        core, fill, _, _ = harness._flip_core("sent")
        core._held_path = held_path
        core.dedupe = c.DedupeStore(state_dir=root)
        ledger = c.ManualLedger(ledger_path)
        ledger.sleeve(W, "BTC").update(
            signed_size=10.0, direction="LONG", position_id="p",
            opened_by_intent_id="seed")
        ledger.save(touched_sleeves=[(W, "BTC")])
        core.ledger = ledger
        builder = harness._pr.ProportionalReductionRegression().setup_builder(10)
        builder.ledger = ledger
        core.audit = c.AuditLogWriter()
        core._send_attempts_path = attempts
        # Exact header; the unrelated row does not match the held opening.
        c.append_csv(attempts, c.SEND_ATTEMPT_FIELDS,
                     {"intent_id": "unrelated"})
        legs, submissions, snapshots, events = [], [], [], []

        def disk():
            return json.loads(held_path.read_text(encoding="utf-8")) if held_path.exists() else []

        def build(f, reason=""):
            legs[:] = builder.build_all(f, reason)
            return legs[:]

        def book(led, intent, fid, qty):
            return led.apply_copy_fill(
                intent, {"copy_fill_id": fid, "side": "SELL",
                         "size": qty, "price": 100.0})

        def record_attempt(intent, status, oid, *, qty=None,
                           order_type="REAL_IOC", terminal_state="", notes=""):
            qty = intent.copy_size if qty is None else qty
            cloid = c.generate_cloid("fixture:" + intent.intent_id + ":" + str(oid))
            c.append_csv(attempts, c.SEND_ATTEMPT_FIELDS,
                         {"created_at": c.utc_now_iso(),
                          "created_at_ms": c.utc_now_ms(),
                          "attempt_id": c.stable_hash(["attempt", intent.intent_id, cloid]),
                          "cloid": cloid, "intent_id": intent.intent_id,
                          "leader_fill_id": intent.fill.leader_fill_id,
                          "leader_wallet": intent.fill.leader_wallet,
                          "coin": intent.fill.coin, "side": intent.copy_side,
                          "sleeve_id": intent.sleeve_id, "position_id": intent.position_id,
                          "copy_size": qty, "copy_notional": qty * 100.0,
                          "limit_price": 100.0, "order_type": order_type,
                          "status": status, "terminal_state": terminal_state,
                          "exchange_order_id": str(oid), "notes": notes})

        def unrelated_close(parent, led, wallet, iid, fid, qty):
            return replace(parent, intent_id=iid,
                           fill=replace(parent.fill, leader_fill_id=fid,
                                        leader_wallet=wallet),
                           sleeve_id=led.sleeve_id(wallet, "BTC"),
                           position_id=led.sleeve(wallet, "BTC").get("position_id", ""),
                           copy_size=qty, copy_notional=qty * 100.0,
                           wallet_position_before=qty,
                           notes="lifecycle=EXIT")

        def close_sender(intent, _reason):
            submissions.append(intent.intent_id)
            if intent.intent_id != legs[0].intent_id:
                return True, "SENT"
            snapshots.append(disk())
            q = intent.copy_size
            # Production recovery transfers BEFORE the IOC fill is booked
            # (Core L8059-76); preserve this order and its real suffix.
            reserved = ledger.reserve_close(intent.sleeve_id, intent.intent_id,
                                            q, ledger.wallet_coin_position(W, "BTC"))
            self.assertEqual(reserved, q)
            rid = intent.intent_id + ":remainder"
            self.assertEqual(ledger.transfer_close_remainder(
                intent.intent_id, rid, q / 2, q), q / 2)
            # The standing remainder may still be live.
            ledger.settle_close(rid, hold=True)
            book(ledger, intent, "owned-ioc-fill", q / 2)
            record_attempt(intent, "ORDER_FILLED", 101)
            # Model the placed-order audit contract L7658-80/8139-43:
            # reservation ID is R, leader fill ID remains C's, quantity is remainder.
            recovery = replace(intent, intent_id=rid, copy_size=q / 2)
            record_attempt(recovery, "ORDER_RESTING", 102,
                           order_type="REAL_GTC_RECOVERY_CLOSE",
                           terminal_state="EXIT_RECOVERY_ACTIVE",
                           notes=(f"intent_id={intent.intent_id}; sleeve_id={intent.sleeve_id}; "
                                  f"position_id={intent.position_id}; coin=BTC; side=SELL; "
                                  f"intended_close_size={q}; queued_close_size={q / 2}; limit_price=100.0"))
            reply = {"status": "ok", "response": {"data": {"statuses": [
                {"filled": {"oid": 101, "totalSz": str(q / 2)}}]}}}
            ok, status, _, _ = c.SenderGateway._parse_hl_response(reply)
            return ok, status

        core.intent_builder.build_all = build
        core.sender.send_if_allowed = close_sender
        core._process_leader_fill_inner(fill, None, "")
        close, opening = legs
        cid, rid = close.intent_id, close.intent_id + ":remainder"
        q = close.copy_size
        self.assertEqual(q, 10.0)
        self.assertEqual(submissions, [cid], "ordinary flip opened before settlement")
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0][0]["intent"]["intent_id"], opening.intent_id)
        self.assertIn("flip_close=" + cid + ";",
                      snapshots[0][0]["intent"]["notes"])

        def restart():
            h, calls, terminals, _ = harness._held.make_holder(held_path)
            h.ledger = c.ManualLedger(ledger_path)
            h.audit = c.AuditLogWriter()
            h._send_attempts_path = attempts
            h.intents_by_id = {}

            def rebuild(f, _reason=""):
                return replace(opening, intent_id="rebuilt-remainder-open",
                               fill=f, copy_size=2.0, copy_notional=200.0,
                               decision="ENTRY_ALLOWED", reason="ENTRY",
                               notes="lifecycle=ENTRY")

            def send(intent, _reason):
                with orders.open(newline="", encoding="utf-8") as fh:
                    rows = [r for r in csv.DictReader(fh)
                            if r["intent_id"] == intent.intent_id]
                events.append((intent, rows, h.intents_by_id.get(intent.intent_id) == intent))
                calls.append(intent)
                record_attempt(intent, "ORDER_FILLED", 103)
                return True, "SENT"

            h.intent_builder.build = rebuild
            h.sender.send_if_allowed = send
            return h, calls, terminals, h._load_held_entries()

        def still_held(h, calls, terminals):
            h._retry_held_entries()
            h._retry_held_entries()
            self.assertEqual(calls, [], "foreign or incomplete close released flip")
            self.assertEqual(terminals, [])
            self.assertEqual(len(disk()), 1)
            self.assertEqual(disk()[0]["intent"]["intent_id"], opening.intent_id)

        h, calls, terminals, restored = restart()
        self.assertEqual(restored, 1)
        self.assertNotIn(cid, h.ledger._close_reserved())
        self.assertEqual(h.ledger._close_settled_records()[cid]["booked"], q / 2)
        self.assertEqual(h.ledger._close_reserved()[rid]["size"], q / 2)
        self.assertTrue(h.ledger._close_reserved()[rid]["transferred"])
        self.assertEqual(h.ledger.wallet_coin_position(W, "BTC"), q / 2)
        still_held(h, calls, terminals)

        # Another leader's successful close is not this flip's remainder.
        other_wallet = "0x" + "b" * 40
        if other_wallet == W:
            other_wallet = "0x" + "c" * 40
        h.ledger.sleeve(other_wallet, "BTC").update(
            signed_size=1.0, direction="LONG", position_id="foreign-position")
        h.ledger.save(touched_sleeves=[(other_wallet, "BTC")])
        other = unrelated_close(close, h.ledger, other_wallet,
                                "foreign-wallet-close", "foreign-wallet-leader-fill", 1.0)
        self.assertNotEqual(other.fill.leader_fill_id, close.fill.leader_fill_id)
        h.audit.append_order_intent(other)
        self.assertEqual(h.ledger.reserve_close(other.sleeve_id, other.intent_id, 1, 1), 1)
        record_attempt(other, "ORDER_FILLED", 201)
        book(h.ledger, other, "foreign-wallet-fill", 1)
        self.assertEqual(h.ledger._close_settled_records()[other.intent_id]["booked"], 1)
        h, calls, terminals, restored = restart()
        self.assertEqual(restored, 1)
        still_held(h, calls, terminals)

        if scenario == "live_foreign":
            # Separate adversarial ledger state: an independent, delayed fill
            # already attributable to another intent flattens the same sleeve
            # while R remains live. No new reservation or new submission is
            # simulated here: apply_copy_fill models a previously executed fill
            # arriving late. This is NOT a claim that the gateway admits it.
            late = unrelated_close(close, h.ledger, W, "late-independent-close",
                                   "late-independent-leader-fill", q / 2)
            h.audit.append_order_intent(late)
            record_attempt(late, "ORDER_FILLED", 203)
            book(h.ledger, late, "late-independent-copy-fill", q / 2)
            h, calls, terminals, restored = restart()
            self.assertEqual(restored, 1)
            self.assertEqual(h.ledger.wallet_coin_position(W, "BTC"), 0)
            self.assertIn(rid, h.ledger._close_reserved())
            self.assertNotIn(rid, h.ledger._close_settled_records())
            self.assertEqual(h.ledger._close_reserved()[rid]["booked"], 0)
            self.assertTrue(h.ledger._close_reserved()[rid]["hold"])
            still_held(h, calls, terminals)  # expected RED on pinned Core
            self.assertEqual(events, [])
            return

        if scenario == "cancelled_foreign":
            # Strong negative: the owned remainder is definitively cancelled
            # with zero fills. Another close on the SAME sleeve then flattens
            # it. Flat + C's partial settlement + R's zero-booked tombstone
            # must not masquerade as the owned remainder having settled.
            h.ledger.settle_close(rid, final_size=0.0)
            self.assertNotIn(rid, h.ledger._close_reserved())
            self.assertEqual(h.ledger._close_settled_records()[rid]["booked"], 0)
            unrelated = unrelated_close(close, h.ledger, W,
                                        "unrelated-same-sleeve-close",
                                        "unrelated-same-sleeve-leader-fill", q / 2)
            self.assertNotEqual(unrelated.fill.leader_fill_id, close.fill.leader_fill_id)
            h.audit.append_order_intent(unrelated)
            self.assertEqual(h.ledger.reserve_close(
                unrelated.sleeve_id, unrelated.intent_id, q / 2, q / 2), q / 2)
            record_attempt(unrelated, "ORDER_FILLED", 202)
            book(h.ledger, unrelated, "unrelated-same-sleeve-fill", q / 2)
            h, calls, terminals, restored = restart()
            self.assertEqual(restored, 1)
            self.assertEqual(h.ledger.wallet_coin_position(W, "BTC"), 0)
            self.assertEqual(h.ledger._close_settled_records()[cid]["booked"], q / 2)
            self.assertEqual(h.ledger._close_settled_records()[rid]["booked"], 0)
            self.assertEqual(h.ledger._close_settled_records()[unrelated.intent_id]["booked"], q / 2)
            still_held(h, calls, terminals)  # expected RED on pinned Core
            self.assertEqual(events, [])
            return

        # Positive control: only the actual transferred identity is booked.
        remainder = replace(close, intent_id=rid, copy_size=q / 2)
        book(h.ledger, remainder, "owned-remainder-fill", q / 2)
        h, calls, terminals, restored = restart()
        self.assertEqual(restored, 1)
        self.assertEqual(h.ledger.wallet_coin_position(W, "BTC"), 0)
        self.assertNotIn(cid, h.ledger._close_reserved())
        self.assertNotIn(rid, h.ledger._close_reserved())
        self.assertEqual(h.ledger._close_settled_records()[cid]["booked"], q / 2)
        self.assertEqual(h.ledger._close_settled_records()[rid]["booked"], q / 2)
        # An already-settled reservation cannot book the same close again.
        h.ledger.settle_close(rid, booked=q / 2)
        h, calls, terminals, restored = restart()
        self.assertEqual(restored, 1)
        self.assertEqual(h.ledger._close_settled_records()[rid]["booked"], q / 2)
        if scenario == "legacy":
            # Old settlement rows recorded booked size only. Even positive C and R and a flat sleeve
            # cannot supply the missing authoritative transfer edge or original reservation bounds.
            settled = h.ledger._close_settled_records().copy()
            for leg_id in (cid, rid):
                settled[leg_id] = {key: settled[leg_id][key] for key in ("booked", "ts_ms")}
            c.atomic_write_json(h.ledger._settled_path, settled)
            h, calls, terminals, restored = restart()
            self.assertEqual(restored, 1)
            still_held(h, calls, terminals)
            self.assertEqual(events, [])
            return
        h._retry_held_entries()
        h._retry_held_entries()
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(events), 1)
        intent, rows, registered = events[0]
        self.assertTrue(registered)
        self.assertEqual(c.classify_send_lifecycle(intent), "ENTRY")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["leader_fill_id"], row["leader_wallet"],
                          row["coin"], row["copy_side"], row["sleeve_id"]),
                         (opening.fill.leader_fill_id, W, "BTC", "SELL", opening.sleeve_id))
        self.assertEqual(terminals, [])
        self.assertEqual(disk(), [])
        h, calls, terminals, restored = restart()
        self.assertEqual(restored, 0)
        h._retry_held_entries()
        self.assertEqual(calls, [])
        self.assertEqual(terminals, [])
        self.assertEqual(len(events), 1)
        self.assertEqual(submissions, [cid])

    def test_foreign_settlement_cannot_release_owned_remainder(self):
        self._exercise("cancelled_foreign")

    def test_live_remainder_blocks_even_if_independent_fill_flattens_sleeve(self):
        self._exercise("live_foreign")

    def test_owned_remainder_releases_once_across_restart(self):
        self._exercise("owned")

    def test_legacy_suffix_and_positive_bookings_do_not_prove_transfer(self):
        self._exercise("legacy")

    def test_restart_after_settlement_write_but_before_reservation_removal_holds(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "ledger.json"
        led = c.ManualLedger(path)
        cid, rid = "crash-close", "crash-close:remainder"
        self.assertEqual(led.reserve_close(led.sleeve_id(W, "BTC"), cid, 2.0, 2.0), 2.0)
        self.assertEqual(led.transfer_close_remainder(cid, rid, 1.0, 2.0), 1.0)
        led.settle_close(cid, booked=1.0)
        write_json = c.atomic_write_json

        def fail_reservation_removal(dst, data):
            if dst == led._reserve_path:
                raise OSError("simulated crash before reservation removal")
            return write_json(dst, data)

        with patch.object(c, "atomic_write_json", fail_reservation_removal):
            with self.assertRaises(OSError):
                led.settle_close(rid, booked=1.0)
        restarted = c.ManualLedger(path)
        self.assertIn(rid, restarted._close_reserved())
        self.assertEqual(restarted._close_settled_records()[rid]["booked"], 1.0)
        self.assertEqual(restarted.wallet_coin_position(W, "BTC"), 0.0)
        held = SimpleNamespace(notes=f"pre_flip_sign=1;flip_close={cid};",
                               fill=SimpleNamespace(leader_wallet=W, coin="BTC"))
        self.assertFalse(c.LiveCopyCore._flip_close_settled(SimpleNamespace(ledger=restarted), held))


if __name__ == "__main__":
    unittest.main(verbosity=2)
