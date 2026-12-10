"""The watchdog's runtime check no longer refuses on interpreter version. Run: python -m pytest -q test_watchdog_runtime_pin.py"""
import unittest
from unittest import mock

import run_watchdog


class WatchdogRuntimeIdentityTests(unittest.TestCase):
    def test_validate_runs_before_the_watchdog_loop(self):
        with mock.patch.object(run_watchdog, "validate_current_runtime", return_value={}) as validate, \
             mock.patch.object(run_watchdog, "_acquire_instance_lock", return_value=None), \
             mock.patch.object(run_watchdog, "write_once") as write_once:
            self.assertEqual(run_watchdog.main(["run_watchdog.py", "audit"]), 3)
        validate.assert_called_once()
        write_once.assert_not_called()


if __name__ == "__main__":
    unittest.main()
