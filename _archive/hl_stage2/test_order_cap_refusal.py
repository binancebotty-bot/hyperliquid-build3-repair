import os, tempfile, unittest
os.environ.update({"HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(), "HL_LIVE_ENV_FILE": "missing.env", "HL_LIVE_SCOPE_SWEEP_THREAD": "0"})
import HL_Live_Copy_Service_Core as c


class OrderCapRefusal(unittest.TestCase):
    def test_cap_off_allows_entries_at_any_size(self):
        for raw in (None, 0, 0.0, "0"):
            with self.subTest(raw=raw):
                self.assertEqual(c._order_cap_refusal("ENTRY", raw, 10_000.0), "")
                self.assertEqual(c._order_cap_refusal("ADD", raw, 10_000.0), "")

    def test_entry_over_cap_is_refused_and_within_cap_allowed(self):
        self.assertEqual(c._order_cap_refusal("ENTRY", 50.0, 60.0), "MAX_ORDER_NOTIONAL_EXCEEDED_AT_WIRE")
        self.assertEqual(c._order_cap_refusal("ADD", 50.0, 60.0), "MAX_ORDER_NOTIONAL_EXCEEDED_AT_WIRE")
        self.assertEqual(c._order_cap_refusal("ENTRY", 50.0, 50.0), "")

    def test_unreadable_cap_fails_closed_for_entries_and_adds(self):
        for raw in (True, False, "not-a-number", float("nan"), float("inf"), -5.0, "-5", [], {}):
            with self.subTest(raw=repr(raw)):
                self.assertEqual(c._order_cap_refusal("ENTRY", raw, 1.0), "MAX_ORDER_NOTIONAL_UNAVAILABLE")
                self.assertEqual(c._order_cap_refusal("ADD", raw, 1.0), "MAX_ORDER_NOTIONAL_UNAVAILABLE")

    def test_closes_are_never_blocked_by_the_cap(self):
        for lifecycle in ("EXIT", "REDUCE"):
            for raw in (True, "not-a-number", -5.0, 1.0):
                with self.subTest(lifecycle=lifecycle, raw=repr(raw)):
                    self.assertEqual(c._order_cap_refusal(lifecycle, raw, 1_000_000.0), "")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(OrderCapRefusal)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
