"""Boundary test for the zero-info-read classifier: a read is allowed only when the follower mid cache is older than the 2 s TTL."""
import unittest

from test_hotpath_replay_bench import classify_mid_age

TTL, BOUND = 2000.0, 5000.0


class TtlBoundary(unittest.TestCase):
    def test_just_under_the_ttl_is_avoidable(self):
        self.assertEqual(classify_mid_age(1999.0, TTL, BOUND), "AVOIDABLE")
        self.assertEqual(classify_mid_age(1999.999, TTL, BOUND), "AVOIDABLE")

    def test_at_the_ttl_is_still_avoidable(self):
        self.assertEqual(classify_mid_age(2000.0, TTL, BOUND), "AVOIDABLE")

    def test_just_over_the_ttl_is_required(self):
        self.assertEqual(classify_mid_age(2000.001, TTL, BOUND), "REQUIRED")
        self.assertEqual(classify_mid_age(2001.0, TTL, BOUND), "REQUIRED")

    def test_bound_edges(self):
        self.assertEqual(classify_mid_age(5000.0, TTL, BOUND), "REQUIRED")
        self.assertEqual(classify_mid_age(5000.001, TTL, BOUND), "STALE")

    def test_scaled_limits_keep_the_same_edges(self):
        scale = 0.5
        self.assertEqual(classify_mid_age(1000.0 * 0.999, 2000 * scale, 5000 * scale), "AVOIDABLE")
        self.assertEqual(classify_mid_age(1000.0 * 1.001, 2000 * scale, 5000 * scale), "REQUIRED")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TtlBoundary)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"TOTAL={result.testsRun} FAILED={len(result.failures)+len(result.errors)}")
    raise SystemExit(not result.wasSuccessful())
