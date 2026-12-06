"""Red-first tests for the integrity clear control (task 4).

Historical reds clear with one click; active reds need a typed reason and are marked
active_ack; nothing is deleted; every clear writes an audit row; a new active red still
raises the banner.
"""
import json
import tempfile
import unittest
from pathlib import Path

import integrity_clear as ic


def _row(rid, active=False):
    return {"row_id": rid, "state": "ACTIVE_RED" if active else "HISTORICAL_RED",
            "plain_reason": "stale red from before restart"}


class IntegrityClearTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.audit = Path(self.tmp.name) / "integrity_clear_audit.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def _audit(self):
        return [json.loads(l) for l in self.audit.read_text(encoding="utf-8").splitlines() if l.strip()]

    def test_historical_clears_with_no_reason(self):
        out = ic.clear_rows([_row("H1")], ["H1"], who="boss", reason=None, audit_path=self.audit)
        self.assertTrue(out["ok"])
        self.assertEqual(out["cleared"], ["H1"])
        self.assertEqual(self._audit()[0]["action"], "CLEARED_HISTORICAL")

    def test_clear_all_touches_historical_only(self):
        rows = [_row("H1"), _row("H2"), _row("A1", active=True)]
        out = ic.clear_rows(rows, "ALL_HISTORICAL", who="boss", reason=None, audit_path=self.audit)
        self.assertEqual(sorted(out["cleared"]), ["H1", "H2"])

    def test_active_needs_typed_reason(self):
        out = ic.clear_rows([_row("A1", active=True)], ["A1"], who="boss", reason="", audit_path=self.audit)
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"], "ACTIVE_RED_NEEDS_REASON")
        self.assertFalse(self.audit.exists())

    def test_active_with_reason_is_active_ack_and_stays_visible(self):
        rows = [_row("A1", active=True)]
        out = ic.clear_rows(rows, ["A1"], who="boss", reason="checked on exchange, flat", audit_path=self.audit)
        self.assertTrue(out["ok"])
        self.assertEqual(self._audit()[0]["action"], "ACTIVE_ACK")
        self.assertEqual(len(rows), 1)  # nothing deleted
        view = ic.view_status(rows, self.audit)
        self.assertEqual(view["A1"]["display"], "acknowledged")
        self.assertEqual(view["A1"]["plain_reason"], "stale red from before restart")

    def test_new_active_red_still_raises_banner(self):
        ic.clear_rows([_row("A1", active=True)], ["A1"], who="boss", reason="ok", audit_path=self.audit)
        status = ic.banner([_row("A1", active=True), _row("A2", active=True)], self.audit)
        self.assertEqual(status["level"], "red")
        self.assertEqual(status["unacknowledged_active"], ["A2"])

    def test_nothing_auto_cleared(self):
        self.assertEqual(ic.view_status([_row("H1")], self.audit)["H1"]["display"], "red")


if __name__ == "__main__":
    unittest.main()
