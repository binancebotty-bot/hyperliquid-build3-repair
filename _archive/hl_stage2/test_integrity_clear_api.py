"""Red-first tests for the integrity clear endpoint and the banner it drives (HL_Copy_App_SSOT).

The banner must go red for an unacknowledged active red, turn back to red for a new one, and stop
blocking on historical reds once they are cleared. The clear request must refuse an active red with no reason.
"""
import json
import tempfile
import time
import unittest
from pathlib import Path

import HL_Copy_App_SSOT as app


def _core(intent, active=True, lifecycle="ENTRY"):
    return {"created_at": "2026-12-06T10:00:00+00:00", "intent_id": intent, "leader_wallet": "0xL", "coin": "BTC",
            "decision": "OPEN", "leader_lifecycle": lifecycle, "reason": "copy-required intent lacks proof",
            "classification": "ACTIVE_RED" if active else "HISTORICAL_UNRESOLVED_ACTIVE_RED"}


def _status(active=(), historical=(), active_total=None, hist_total=None):
    return {"available": True, "status": "RED", "reasons": [],
            "counts": {"ACTIVE_RED": len(active) if active_total is None else active_total},
            "hard_copy_invariant": {
                "counts": {"ACTIVE_RED": len(active) if active_total is None else active_total},
                "active_red_rows_all": list(active), "active_red_rows": list(active)[-25:],
                "historical_unresolved_active_red_count": len(historical) if hist_total is None else hist_total,
                "historical_unresolved_active_red_rows_all": list(historical),
                "historical_unresolved_active_red_rows": list(historical)[-25:]}}


class ApiTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = app.INTEGRITY_CLEAR_AUDIT_FILE
        app.INTEGRITY_CLEAR_AUDIT_FILE = Path(self.tmp.name) / "integrity_clear_audit.jsonl"

    def tearDown(self):
        app.INTEGRITY_CLEAR_AUDIT_FILE = self._old
        self.tmp.cleanup()

    def _health(self, status):
        now = int(time.time() * 1000)
        svc = {"started_at_ms": now - 10_000, "last_state_write_ms": now, "networks": {}}
        return app._build_health_summary(svc, status, now_ms=now)


class ClearRequestTests(ApiTestBase):
    def test_active_red_without_reason_is_refused(self):
        st = _status(active=[_core("A1")])
        out = app._integrity_clear_request({"row_ids": ["A1"], "reason": ""}, status=st)
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"], "ACTIVE_RED_NEEDS_REASON")
        self.assertFalse(app.INTEGRITY_CLEAR_AUDIT_FILE.exists())

    def test_active_red_with_reason_is_acked_and_row_is_kept(self):
        st = _status(active=[_core("A1")])
        out = app._integrity_clear_request({"row_ids": ["A1"], "reason": "flat on exchange"}, status=st)
        self.assertTrue(out["ok"])
        rows = app._integrity_clear_open(st)["rows"]
        self.assertEqual([r["row_id"] for r in rows], ["A1"])
        audit = [json.loads(l) for l in app.INTEGRITY_CLEAR_AUDIT_FILE.read_text().splitlines()]
        self.assertEqual(audit[0]["action"], "ACTIVE_ACK")
        self.assertEqual(audit[0]["reason"], "flat on exchange")

    def test_clear_all_historical_one_request(self):
        st = _status(historical=[_core(f"H{i}", active=False) for i in range(3)])
        out = app._integrity_clear_request({"row_ids": "ALL_HISTORICAL", "reason": ""}, status=st)
        self.assertEqual(len(out["cleared"]), 3)
        self.assertEqual(app._integrity_clear_open(st)["historical_open"], 0)

    def test_bad_row_ids_refused(self):
        out = app._integrity_clear_request({"row_ids": "everything"}, status=_status())
        self.assertFalse(out["ok"])


class BannerTests(ApiTestBase):
    def test_unacknowledged_active_red_is_red_banner(self):
        h = self._health(_status(active=[_core("A1")]))
        self.assertEqual(h["level"], "red")
        self.assertIn("not yet acknowledged", h["text"])

    def test_acknowledged_active_red_no_longer_red(self):
        st = _status(active=[_core("A1")])
        app._integrity_clear_request({"row_ids": ["A1"], "reason": "checked"}, status=st)
        h = self._health(st)
        self.assertNotEqual(h["level"], "red")

    def test_new_active_red_after_ack_raises_red_banner(self):
        app._integrity_clear_request({"row_ids": ["A1"], "reason": "checked"}, status=_status(active=[_core("A1")]))
        h = self._health(_status(active=[_core("A1"), _core("A9")]))
        self.assertEqual(h["level"], "red")

    def test_historical_red_red_until_cleared(self):
        st = _status(historical=[_core("H1", active=False)], hist_total=48)
        self.assertEqual(self._health(st)["level"], "red")
        app._integrity_clear_request({"row_ids": "ALL_HISTORICAL", "reason": ""}, status=st)
        self.assertEqual(self._health(_status(historical=[_core("H1", active=False)], hist_total=48))["level"], "red")


if __name__ == "__main__":
    unittest.main()
