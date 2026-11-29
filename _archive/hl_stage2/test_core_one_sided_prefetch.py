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
        self.gw.cfg.send_mode_now = lambda: "ON"  # book reads happen only while sending is ON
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


    def test_cycle_refresh_reads_only_coins_named_by_recent_fills(self):
        self.gw.note_book_coin("ETH")
        self.assertEqual(self.gw.refresh_watched_books(), 1)
        self.assertEqual(self.reads, ["ETH"])

    def test_refresh_drops_coins_not_seen_within_the_window(self):
        self.gw.__dict__.setdefault("_book_watch", {})["OLD"] = c.utc_now_ms() - 120_000
        self.assertEqual(self.gw.refresh_watched_books(), 0)
        self.assertNotIn("OLD", self.gw.__dict__["_book_watch"])
        self.assertEqual(self.reads, [])

    def test_noting_a_coin_never_reads_the_network(self):
        self.gw.note_book_coin("BTC")
        self.assertEqual(self.reads, [])


    def test_kick_returns_at_once_even_when_the_book_endpoint_is_slow(self):
        import time as _t
        c.BOOK_SIDES_FETCHER = lambda payload: (_t.sleep(1.0) or (3, 3))
        self.gw.note_book_coin("SOL")
        t0 = _t.monotonic()
        self.assertTrue(self.gw.kick_watched_books())
        self.assertLess(_t.monotonic() - t0, 0.3)

    def test_kick_does_not_double_up_a_refresh_still_running(self):
        import threading as _th
        gate = _th.Event()
        c.BOOK_SIDES_FETCHER = lambda payload: (gate.wait(5) or (3, 3))
        self.gw.note_book_coin("SOL")
        self.assertTrue(self.gw.kick_watched_books())
        self.assertFalse(self.gw.kick_watched_books())
        gate.set()
        self.gw.__dict__["_book_kick_thread"].join(5)

    def test_budget_stops_new_reads_once_spent(self):
        for coin in ("A1", "B2", "C3"):
            self.gw.note_book_coin(coin)
        self.assertEqual(self.gw.refresh_watched_books(budget_sec=0.0), 0)
        self.assertEqual(self.reads, [])

    def test_cache_older_than_five_seconds_lets_the_send_through(self):
        self.gw._refresh_book_sides("BTC")
        self.gw.__dict__["_book_sides_cache"]["BTC"] = (c.utc_now_ms() - 5001, (3, 0))
        self.assertEqual(self.gw._cached_book_sides("BTC"), None)
        self.assertEqual(self.gw._one_sided_book_block(self.intent), "")


    def _set_mode(self, mode):
        self.gw.cfg.send_mode_now = lambda: mode

    def test_send_off_makes_no_l2book_request(self):
        self._set_mode("OFF")
        self.gw.note_book_coin("BTC")
        self.assertFalse(self.gw.kick_watched_books())
        self.assertEqual(self.gw.refresh_watched_books(), 0)
        self.assertIsNone(self.gw._refresh_book_sides("BTC"))
        self.assertEqual(self.reads, [])

    def test_close_only_makes_no_l2book_request(self):
        self._set_mode("CLOSE")
        self.gw.note_book_coin("BTC")
        self.assertIsNone(self.gw._refresh_book_sides("BTC"))
        self.assertEqual(self.reads, [])

    def test_send_on_does_read_the_book(self):
        self._set_mode("ON")
        self.gw.note_book_coin("BTC")
        self.assertTrue(self.gw.kick_watched_books())
        self.gw.__dict__["_book_kick_thread"].join(5)
        self.assertEqual(self.reads, ["BTC"])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(OneSidedGuardPrefetch)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
