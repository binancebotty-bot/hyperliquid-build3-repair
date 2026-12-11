import datetime as dt
import sys
import unittest

NOW = dt.datetime(2026, 12, 7, 9, 30, 0, tzinfo=dt.timezone.utc)


def _fresh_status(alerts):
    from engine_watchdog import build_status
    return build_status(alerts, NOW)


class GuardedBannerHealth(unittest.TestCase):
    def setUp(self):
        sys.modules.pop("banner_guard", None)

    def test_green_status_leaves_health_alone(self):
        from banner_guard import apply_guarded_health
        banner = {"account_value": 1.0}
        apply_guarded_health(banner, _fresh_status([]), NOW)
        self.assertNotIn("health", banner)

    def test_red_status_sets_red_health(self):
        from banner_guard import apply_guarded_health
        banner = {}
        apply_guarded_health(banner, _fresh_status(["snapshot stale"]), NOW)
        self.assertEqual(banner["health"]["level"], "red")

    def test_watchdog_import_failure_is_red_and_does_not_raise(self):
        # Simulate the watchdog module being unavailable; the UI must not crash.
        status = _fresh_status([])  # build before blocking: the fixture itself imports engine_watchdog
        saved = sys.modules.get("engine_watchdog")
        sys.modules["engine_watchdog"] = None
        try:
            from banner_guard import apply_guarded_health
            banner = {}
            apply_guarded_health(banner, status, NOW)
            self.assertEqual(banner["health"]["level"], "red")
            self.assertIn("Watchdog unavailable", banner["health"]["text"])
        finally:
            if saved is None:
                sys.modules.pop("engine_watchdog", None)
            else:
                sys.modules["engine_watchdog"] = saved


if __name__ == "__main__":
    unittest.main()
