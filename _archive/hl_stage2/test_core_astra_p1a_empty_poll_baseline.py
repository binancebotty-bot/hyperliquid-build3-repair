# Astra P1(a): a successful EMPTY follower poll must complete the copy-account baseline, so the first real own
# fill after it is booked, not swallowed as a historical baseline fill. Also: a page-capped PARTIAL read taken before
# any baseline must not complete it, and a restart after a HOT-poll baseline must keep it (exactly-once).
# Runs under python 3.11:   py -3.11 -m unittest test_core_astra_p1a_empty_poll_baseline -v
import os, tempfile, unittest
os.environ.update({"HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(), "HL_LIVE_ENV_FILE": "missing.env", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
                   "HL_LIVE_DISABLE_NETWORK_REFRESH": "1", "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0"})
import HL_Live_Copy_Service_Core as c

W = "0x" + "a" * 40


class EmptyPoll:
    def poll_copy_account_fills(self, user_wallet, start_ms, end_ms=None, **_k):
        return [], "COPY_ACCOUNT_POLLED"


class PartialPoll:
    def poll_copy_account_fills(self, user_wallet, start_ms, end_ms=None, **_k):
        return ([{"copy_fill_id": "astra-p1a-page-1", "coin": "ETH", "side": "BUY", "price": "1000", "size": "0.01",
                  "timestamp_ms": c.utc_now_ms() - 1000}], "COPY_ACCOUNT_POLL_PARTIAL")


class OwnFillPoll:
    def poll_copy_account_fills(self, user_wallet, start_ms, end_ms=None, **_k):
        return ([{"copy_fill_id": "astra-p1a-own-1", "coin": "ETH", "side": "BUY", "price": "1000", "size": "0.01",
                  "timestamp_ms": c.utc_now_ms()}], "COPY_ACCOUNT_POLLED")


def _fresh_state():
    for path in (c.COPY_POLL_STATE_FILE, c.CORE_RUNTIME_STATE_FILE, c.SERVICE_STATE_FILE):
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass


class AstraP1aEmptyPollBaseline(unittest.TestCase):
    def setUp(self):
        _fresh_state()

    def test_empty_poll_completes_baseline_and_first_own_fill_is_booked(self):
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = EmptyPoll()
        core.run_cycle(use_source_csv=False, poll_live=False, poll_copy=True, reconcile_exchange=False)
        self.assertTrue(core.dedupe.copy_account_baseline_set, "an empty successful poll must complete the copy baseline")
        core.copy_ingestor = OwnFillPoll()
        summary = core.run_cycle(use_source_csv=False, poll_live=False, poll_copy=True, reconcile_exchange=False)
        self.assertNotEqual(summary.copy_account_status, "COPY_ACCOUNT_BASELINED")
        self.assertEqual(summary.copy_fills_baselined, 0, "first own fill after an empty baseline was baselined away")

    def test_page_capped_partial_read_before_baseline_keeps_baseline_incomplete(self):
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = PartialPoll()
        cursor_before = c.copy_cursor_ms()
        summary = core.run_cycle(use_source_csv=False, poll_live=False, poll_copy=True, reconcile_exchange=False)
        self.assertFalse(core.dedupe.copy_account_baseline_set, "a page-capped read must not complete the baseline")
        self.assertNotEqual(summary.copy_account_status, "COPY_ACCOUNT_BASELINED")
        self.assertEqual(c.copy_cursor_ms(), cursor_before, "a held read must not move the copy cursor")

    def test_restart_after_hot_baseline_keeps_it_and_first_own_fill_counts_once(self):
        core = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)
        core.copy_ingestor = EmptyPoll()
        core.copy_poll_once(c.CycleSummary(), hot=True)  # hot poll: the gap the review named (no dedupe checkpoint)
        self.assertTrue(core.dedupe.copy_account_baseline_set)
        restarted = c.LiveCopyCore(source_csv=c.RAW_LEADER_FILLS_CSV)  # process restart: state comes from disk
        self.assertTrue(restarted.dedupe.copy_account_baseline_set, "a hot-poll baseline must survive a restart")
        restarted.copy_ingestor = OwnFillPoll()
        summary = c.CycleSummary()
        restarted.copy_poll_once(summary, hot=False)
        self.assertNotEqual(summary.copy_account_status, "COPY_ACCOUNT_BASELINED")
        self.assertEqual(summary.copy_fills_baselined, 0)


if __name__ == "__main__":
    unittest.main()
