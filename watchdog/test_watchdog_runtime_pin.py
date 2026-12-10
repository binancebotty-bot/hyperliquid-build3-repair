import contextlib
import io
import unittest
from unittest import mock

import launcher_pin
import run_watchdog


class WatchdogRuntimePinTests(unittest.TestCase):
    def test_main_refuses_to_start_with_runtime_version_different_from_pin(self):
        stderr = io.StringIO()
        with mock.patch.object(launcher_pin.sys, "version_info", (3, 13, 9)):
            with contextlib.redirect_stderr(stderr):
                result = run_watchdog.main(["run_watchdog.py", str(launcher_pin.PINNED_AUDIT_DIR)])

        self.assertEqual(result, 2)
        self.assertIn("watchdog start refused: Python version mismatch", stderr.getvalue())

    def test_refusal_happens_before_any_watchdog_work(self):
        stderr = io.StringIO()
        with mock.patch.object(launcher_pin.sys, "version_info", (3, 13, 9)), \
             mock.patch.object(run_watchdog, "validate_current_runtime") as validate, \
             mock.patch.object(run_watchdog, "write_once") as write_once, \
             mock.patch.object(run_watchdog.time, "sleep") as sleep, \
             contextlib.redirect_stderr(stderr):
            result = run_watchdog.main(["run_watchdog.py", str(launcher_pin.PINNED_AUDIT_DIR)])

        self.assertEqual(result, 2)
        validate.assert_not_called()
        write_once.assert_not_called()
        sleep.assert_not_called()

    def test_version_check_accepts_pinned_runtime(self):
        launcher_pin.check_runtime_version((3, 14, 0))


if __name__ == "__main__":
    unittest.main()
