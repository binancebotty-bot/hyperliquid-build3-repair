import os, tempfile, unittest
os.environ.update({"HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(), "HL_LIVE_ENV_FILE": "missing.env", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
                   "HL_LIVE_MOCK_SEND": "1"})
import HL_Live_Copy_Service_Core as c
from pathlib import Path

W = "0x" + "a" * 40


class OneSidedGuardPrefetch(unittest.TestCase):
    def setUp(self):
        self.reads = []
        self.book = {"sides": (3, 0)}
        c.BOOK_SIDES_FETCHER = lambda payload: (self.reads.append(payload["coin"]) or self.book["sides"])
        self.gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), c.ManualLedger(path=Path(tempfile.mkdtemp()) / "l.json"))
        self.intent = c.IntentBuilder(c.ConfigManager(), self.gw.ledger).build(
            c.LeaderFill("f", W, "BTC", "BUY", 100.0, 1.0, c.utc_now_ms(), "TEST"))

    def tearDown(self):
        c.BOOK_SIDES_FETCHER = None

    def test_guard_never_reads_the_network_in_the_send_window(self):
        self.assertEqual(self.gw._one_sided_book_block(self.intent), "")
        self.assertEqual(self.reads, [])

    def test_prewarm_refresh_fills_the_cache_and_the_guard_blocks_a_one_sided_book(self):
        self.gw._refresh_book_sides("BTC")
        self.assertEqual(self.reads, ["BTC"])
        self.assertIn("one-sided", self.gw._one_sided_book_block(self.intent))
        self.assertEqual(self.reads, ["BTC"])  # the guard itself read nothing

    def test_two_sided_book_is_allowed(self):
        self.book["sides"] = (3, 2)
        self.gw._refresh_book_sides("BTC")
        self.assertEqual(self.gw._one_sided_book_block(self.intent), "")

    def test_refresh_is_cached_for_one_second(self):
        self.gw._refresh_book_sides("BTC")
        self.gw._refresh_book_sides("BTC")
        self.assertEqual(self.reads, ["BTC"])

    def test_stale_cache_is_a_miss_and_the_send_is_not_blocked_by_it(self):
        self.gw._refresh_book_sides("BTC")
        self.gw.__dict__["_book_sides_cache"]["BTC"] = (c.utc_now_ms() - 6000, (3, 0))
        self.assertEqual(self.gw._one_sided_book_block(self.intent), "")

    def test_failed_refresh_is_not_cached(self):
        self.book["sides"] = None
        self.gw._refresh_book_sides("BTC")
        self.assertEqual(self.gw.__dict__.get("_book_sides_cache", {}), {})


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(OneSidedGuardPrefetch)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
