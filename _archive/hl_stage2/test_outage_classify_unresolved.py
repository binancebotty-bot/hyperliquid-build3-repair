"""Offline CLI contract: provisional/missing decision evidence must fail the outage audit."""
import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class OutageClassifierUnresolvedTest(unittest.TestCase):
    def run_audit(self, ids, intents=(), attempts=(), recon=()):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for file_name, fields, rows in (
                ("order_intents.csv", ("leader_fill_id", "notes"), intents),
                ("send_attempts.csv", ("leader_fill_id", "status"), attempts),
                ("reconciliation.csv", ("leader_fill_id", "terminal_state", "notes"), recon),
            ):
                with (directory / file_name).open("w", encoding="utf-8", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(fields)
                    writer.writerows(rows)
            tool = Path(__file__).resolve().with_name("outage_classify.py")
            return subprocess.run([sys.executable, str(tool), str(directory), "-"],
                                  input="\n".join(ids), capture_output=True, text=True, check=False)

    def test_nonfinal_rows_and_unresolved_merges_fail(self):
        partial = self.run_audit(
            ["intent_only", "unknown", "unclassified", "held", "missing", "unlinked", "merged_held",
             "merged_unknown", "unknown_gtc", "pending_only"],
            intents=[("intent_only", ""), ("held", "merged_leader_fills=1:merged_held"),
                     ("unknown", "merged_leader_fills=1:merged_unknown")],
            attempts=[("intent_only", "pending_send")],
            recon=[("unknown", "SEND_OUTCOME_REVIEW_REQUIRED", ""),
                   ("unclassified", "BLOCKED_SEND_UNCLASSIFIED", ""),
                   ("held", "REPLAY_DEFERRED_TRUTH_UNREADABLE", ""),
                   ("unlinked", "MERGED_INTO_HEAD_COPY", "merged_into=no_head"),
                   ("unknown_gtc", "MISSED_ENTRY_LIMIT_OUTCOME_UNKNOWN", ""),
                   ("pending_only", "PENDING_SEND", "")],
        )
        self.assertIn("BLOCKED_INTENT_NO_TERMINAL", partial.stdout)
        self.assertIn("MERGED_NO_OUTCOME", partial.stdout)
        self.assertIn("MERGED_DEFERRED_OPEN", partial.stdout)
        self.assertIn("MERGED_BLOCKED_SEND_OUTCOME_REVIEW_REQUIRED", partial.stdout)
        self.assertEqual(partial.returncode, 1, partial.stdout + partial.stderr)
        self.assertIn("UNRESOLVED=10 of 10", partial.stdout)

    def test_intent_only_cannot_pass_the_cli(self):
        result = self.run_audit(["intent_only"], intents=[("intent_only", "")],
                                attempts=[("intent_only", "pending_send")])
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("UNRESOLVED=1 of 1", result.stdout)

    def test_unlinked_merge_cannot_pass_the_cli(self):
        result = self.run_audit(["unlinked"], recon=[("unlinked", "MERGED_INTO_HEAD_COPY", "merged_into=no_head")])
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("UNRESOLVED=1 of 1", result.stdout)

    def test_chained_merge_cannot_pass_without_direct_head_evidence(self):
        result = self.run_audit(["a"], recon=[
            ("a", "MERGED_INTO_HEAD_COPY", "merged_into=b"),
            ("b", "MERGED_INTO_HEAD_COPY", "merged_into=missing"),
        ])
        self.assertIn("MERGED_BLOCKED_MERGED_INTO_HEAD_COPY", result.stdout)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("UNRESOLVED=1 of 1", result.stdout)

    def test_exchange_call_error_needing_review_cannot_pass(self):
        result = self.run_audit(["uncertain"], recon=[
            ("uncertain", "EXCHANGE_CALL_ERROR_REVIEW_REQUIRED", ""),
        ])
        self.assertIn("BLOCKED_EXCHANGE_CALL_ERROR_REVIEW_REQUIRED", result.stdout)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("UNRESOLVED=1 of 1", result.stdout)

    def test_proven_send_and_named_skips_keep_their_results(self):
        complete = self.run_audit(
            ["head", "sibling", "flat", "sibling_skip", "net"],
            intents=[("head", "merged_leader_fills=1:sibling")],
            attempts=[("head", "ORDER_FILLED")],
            recon=[("flat", "MISSED_ENTRY_LEADER_ALREADY_CLOSED", ""),
                   ("sibling_skip", "MERGED_INTO_HEAD_COPY", "merged_into=flat"),
                   ("net", "CATCHUP_NET_ZERO", "")],
        )
        self.assertEqual(complete.returncode, 0, complete.stdout + complete.stderr)
        self.assertIn("UNRESOLVED=0 of 5", complete.stdout)
        self.assertIn("MERGED_SENT", complete.stdout)
        self.assertIn("MERGED_SKIPPED_FLAT", complete.stdout)


if __name__ == "__main__":
    unittest.main()
