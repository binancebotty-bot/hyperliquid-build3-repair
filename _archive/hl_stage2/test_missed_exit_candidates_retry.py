"""Fix A: retry-required close rows must be catch-up candidates.

Red before the fix: ENGINE_CLOSE_RETRY_REQUIRED rows were skipped, so nothing re-sent them.
Run as a script: python test_missed_exit_candidates_retry.py  (exit 0 = pass)
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import HL_Live_Copy_Service_Core as core  # noqa: E402


class _Fake:
    matched_intent_ids = set()


def _candidates(rows, copy_fill):
    orig = core.send_attempt_recovery_rows
    core.send_attempt_recovery_rows = lambda: rows
    try:
        return core.CopyFillMatcher._missed_exit_recovery_candidates(_Fake(), copy_fill)
    finally:
        core.send_attempt_recovery_rows = orig


def _row(state, intent="i1"):
    ts = 1796631645000
    return {
        "intent_id": intent, "terminal_state": state, "coin": "KPEPE", "side": "SELL",
        "leader_fill_timestamp_ms": str(ts), "created_at_ms": str(ts), "copy_size": "5",
    }


class MissedExitCandidatesRetry(unittest.TestCase):
    FILL = {"coin": "KPEPE", "side": "SELL", "timestamp_ms": 1796631645000, "size": 5}

    def test_retry_required_row_is_a_candidate(self):
        got = _candidates([_row("ENGINE_CLOSE_RETRY_REQUIRED")], self.FILL)
        self.assertEqual([r["intent_id"] for r in got], ["i1"])

    def test_pending_sdk_retry_row_is_a_candidate(self):
        got = _candidates([_row("EXIT_RECOVERY_PENDING_SDK_RETRY")], self.FILL)
        self.assertEqual([r["intent_id"] for r in got], ["i1"])

    def test_unrelated_terminal_state_is_not_a_candidate(self):
        got = _candidates([_row("SEND_TERMINAL_OTHER")], self.FILL)
        self.assertEqual(got, [])


if __name__ == "__main__":
    suite = unittest.TestLoader().loadTestsFromTestCase(MissedExitCandidatesRetry)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
