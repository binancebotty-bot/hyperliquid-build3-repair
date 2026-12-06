"""Red-first tests for the integrity clear UI: row normalising, idempotent clears, banner after clears.

Written before the implementation. Covers: the operator's clear marks the row acknowledged and keeps it,
a second clear of the same row writes nothing, a clear-all touches only the historical reds not yet cleared,
and the banner is green only when every active red is acknowledged and every historical red is cleared.
"""
import json
import tempfile
import unittest
from pathlib import Path

import integrity_clear as ic


def _core_row(intent, lifecycle="ENTRY", reason="copy-required/no-send intent lacks copied, excluded, or valid close proof"):
    return {"created_at": "2026-12-06T10:00:00+00:00", "intent_id": intent, "leader_wallet": "0xL", "coin": "BTC",
            "decision": "OPEN", "leader_lifecycle": lifecycle, "classification": "ACTIVE_RED", "reason": reason}


class NormaliseRowsTests(unittest.TestCase):
    def test_uses_full_lists_when_present(self):
        hard = {"active_red_rows": [_core_row("A1")], "active_red_rows_all": [_core_row("A1"), _core_row("A2")],
                "historical_unresolved_active_red_rows": [], "historical_unresolved_active_red_rows_all": [
                    {**_core_row("H1"), "classification": "HISTORICAL_UNRESOLVED_ACTIVE_RED"}]}
        rows = ic.normalise_rows(hard)
        self.assertEqual([r["row_id"] for r in rows], ["A1", "A2", "H1"])
        self.assertEqual([r["state"] for r in rows], ["ACTIVE_RED", "ACTIVE_RED", "HISTORICAL_RED"])

    def test_falls_back_to_shown_rows_when_full_list_absent(self):
        rows = ic.normalise_rows({"active_red_rows": [_core_row("A1")]})
        self.assertEqual([r["row_id"] for r in rows], ["A1"])

    def test_plain_reason_and_consequence_present_on_every_row(self):
        rows = ic.normalise_rows({"active_red_rows_all": [_core_row("A1", lifecycle="CLOSE")]})
        self.assertTrue(rows[0]["plain_reason"])
        self.assertIn("exchange", rows[0]["consequence"])
        self.assertTrue(rows[0]["consequence"])


class IdempotentClearTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.audit = Path(self.tmp.name) / "integrity_clear_audit.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def _lines(self):
        if not self.audit.exists():
            return []
        return [json.loads(l) for l in self.audit.read_text(encoding="utf-8").splitlines() if l.strip()]

    def test_second_clear_of_same_historical_row_writes_nothing(self):
        rows = ic.normalise_rows({"historical_unresolved_active_red_rows_all": [{**_core_row("H1")}]})
        ic.clear_rows(rows, ["H1"], who="boss", reason=None, audit_path=self.audit)
        out = ic.clear_rows(rows, ["H1"], who="boss", reason=None, audit_path=self.audit)
        self.assertEqual(out["cleared"], [])
        self.assertEqual(len(self._lines()), 1)

    def test_clear_all_after_partial_clear_only_takes_the_rest(self):
        rows = ic.normalise_rows({"historical_unresolved_active_red_rows_all": [_core_row("H1"), _core_row("H2")]})
        ic.clear_rows(rows, ["H1"], who="boss", reason=None, audit_path=self.audit)
        out = ic.clear_rows(rows, "ALL_HISTORICAL", who="boss", reason=None, audit_path=self.audit)
        self.assertEqual(out["cleared"], ["H2"])

    def test_active_ack_is_idempotent_too(self):
        rows = ic.normalise_rows({"active_red_rows_all": [_core_row("A1")]})
        ic.clear_rows(rows, ["A1"], who="boss", reason="flat on exchange", audit_path=self.audit)
        out = ic.clear_rows(rows, ["A1"], who="boss", reason="flat on exchange", audit_path=self.audit)
        self.assertEqual(out["cleared"], [])
        self.assertEqual(len(self._lines()), 1)


class BannerAfterClearTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.audit = Path(self.tmp.name) / "integrity_clear_audit.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_red_while_any_active_unacknowledged(self):
        rows = ic.normalise_rows({"active_red_rows_all": [_core_row("A1"), _core_row("A2")]})
        ic.clear_rows(rows, ["A1"], who="boss", reason="checked", audit_path=self.audit)
        state = ic.open_counts(rows, self.audit, historical_total=0)
        self.assertEqual(state["active_unacked"], ["A2"])
        self.assertEqual(ic.banner(rows, self.audit)["level"], "red")

    def test_green_only_when_all_active_acked_and_historical_cleared(self):
        rows = ic.normalise_rows({"active_red_rows_all": [_core_row("A1")],
                                  "historical_unresolved_active_red_rows_all": [_core_row("H1")]})
        ic.clear_rows(rows, ["A1"], who="boss", reason="checked", audit_path=self.audit)
        self.assertEqual(ic.open_counts(rows, self.audit, historical_total=1)["historical_open"], 1)
        ic.clear_rows(rows, "ALL_HISTORICAL", who="boss", reason=None, audit_path=self.audit)
        state = ic.open_counts(rows, self.audit, historical_total=1)
        self.assertEqual(state["active_unacked"], [])
        self.assertEqual(state["historical_open"], 0)

    def test_historical_total_larger_than_listed_rows_keeps_red(self):
        # the engine lists only some of its historical reds; the count it reports is the truth for the banner
        rows = ic.normalise_rows({"historical_unresolved_active_red_rows_all": [_core_row("H1")]})
        ic.clear_rows(rows, "ALL_HISTORICAL", who="boss", reason=None, audit_path=self.audit)
        self.assertEqual(ic.open_counts(rows, self.audit, historical_total=48)["historical_open"], 47)

    def test_new_active_red_after_ack_raises_banner(self):
        ic.clear_rows(ic.normalise_rows({"active_red_rows_all": [_core_row("A1")]}), ["A1"], who="boss",
                      reason="checked", audit_path=self.audit)
        rows = ic.normalise_rows({"active_red_rows_all": [_core_row("A1"), _core_row("A9")]})
        self.assertEqual(ic.banner(rows, self.audit)["unacknowledged_active"], ["A9"])


class ReturningRedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.audit = Path(self.tmp.name) / "integrity_clear_audit.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_row_cleared_as_historical_can_be_acked_when_it_returns_active(self):
        ic.clear_rows(ic.normalise_rows({"historical_unresolved_active_red_rows_all": [_core_row("X1")]}),
                      "ALL_HISTORICAL", who="boss", reason=None, audit_path=self.audit)
        rows = ic.normalise_rows({"active_red_rows_all": [_core_row("X1")]})
        out = ic.clear_rows(rows, ["X1"], who="boss", reason="checked flat", audit_path=self.audit)
        self.assertTrue(out["ok"])
        self.assertEqual(out["cleared"], ["X1"])
        self.assertEqual(ic.banner(rows, self.audit)["unacknowledged_active"], [])

    def test_historical_clear_still_skips_already_cleared_row(self):
        rows = ic.normalise_rows({"historical_unresolved_active_red_rows_all": [_core_row("X2")]})
        ic.clear_rows(rows, ["X2"], who="boss", reason=None, audit_path=self.audit)
        self.assertEqual(ic.clear_rows(rows, ["X2"], who="boss", reason=None, audit_path=self.audit)["cleared"], [])


if __name__ == "__main__":
    unittest.main()
