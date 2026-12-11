"""Offline held flip open restart regression; the sender is entirely fake."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import test_flip_open_held_durable_20261210 as fixture

c = fixture.c


class FlipOpenRestartIdempotence(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.held_path = root / "held.json"
        self.attempt_path = root / "attempts.csv"
        self.calls = []
        self.real_write = c.atomic_write_json

    def holder(self, rebuilt_id="rebuilt-open", outcome="sent"):
        holder, _, terminal, alerts = fixture.make_holder(self.held_path)
        holder._send_attempts_path = self.attempt_path
        holder.ledger = SimpleNamespace(wallet_coin_position=lambda *_: 0.0,
                                        _close_reserved=dict,
                                        _close_settled_records=lambda: {"close": {"booked": 1}})
        holder.intent_builder.build = lambda f, _: replace(
            fixture.open_intent_sized(f), intent_id=rebuilt_id)

        def send(intent, _reason):
            self.calls.append(intent.intent_id)
            if outcome == "refused":
                return False, "NOT_READY"
            c.append_csv(self.attempt_path, c.SEND_ATTEMPT_FIELDS,
                         {"intent_id": intent.intent_id})
            if outcome == "raise":
                raise OSError("lost reply after fake submission")
            return True, "SENT"

        holder.sender.send_if_allowed = send
        self.assertTrue(not terminal)
        return holder, alerts

    def seed(self, holder):
        self.assertTrue(holder._hold_flip_open_leg(fixture.open_intent(), -1, "close"))

    def restart_and_check_no_resend(self):
        restarted, alerts = self.holder(rebuilt_id="different-rebuild-on-restart")
        self.assertEqual(restarted._load_held_entries(), 1)
        restarted._retry_held_entries()
        restarted._retry_held_entries()
        self.assertEqual(self.calls, ["rebuilt-open"])
        self.assertEqual(len(json.loads(self.held_path.read_text(encoding="utf-8"))), 1)
        self.assertTrue(any("earlier send row" in str(kwargs) for _, kwargs in alerts))

    def test_exception_after_rebuilt_attempt_survives_restart(self):
        holder, _ = self.holder(outcome="raise")
        self.seed(holder)
        holder._retry_held_entries()
        self.assertEqual(self.calls, ["rebuilt-open"])
        self.restart_and_check_no_resend()

    def test_failed_hold_removal_survives_restart(self):
        holder, _ = self.holder()
        self.seed(holder)

        def fail_removal(path, rows):
            if path == self.held_path and not rows:
                raise OSError("simulated hold removal write failure")
            return self.real_write(path, rows)

        with patch.object(c, "atomic_write_json", fail_removal):
            holder._retry_held_entries()
        self.assertEqual(self.calls, ["rebuilt-open"])
        self.restart_and_check_no_resend()

    def test_failed_binding_persistence_blocks_first_send(self):
        holder, alerts = self.holder()
        self.seed(holder)

        def fail_write(path, rows):
            if path == self.held_path:
                raise OSError("simulated held journal write failure")
            return self.real_write(path, rows)

        with patch.object(c, "atomic_write_json", fail_write):
            holder._retry_held_entries()
        self.assertEqual(self.calls, [])
        self.assertEqual(len(json.loads(self.held_path.read_text(encoding="utf-8"))), 1)
        self.assertTrue(any("not durable" in str(kwargs) for _, kwargs in alerts))
        holder._retry_held_entries()
        self.assertEqual(self.calls, ["rebuilt-open"])

    def test_refusal_without_attempt_can_retry_the_same_pinned_identity(self):
        holder, _ = self.holder(outcome="refused")
        self.seed(holder)
        holder._retry_held_entries()
        self.assertFalse(self.attempt_path.exists())
        restarted, _ = self.holder(rebuilt_id="different-rebuild-on-restart")
        self.assertEqual(restarted._load_held_entries(), 1)
        restarted._retry_held_entries()
        self.assertEqual(self.calls, ["rebuilt-open", "rebuilt-open"])
        self.assertEqual(json.loads(self.held_path.read_text(encoding="utf-8")), [])


if __name__ == "__main__":
    unittest.main()
