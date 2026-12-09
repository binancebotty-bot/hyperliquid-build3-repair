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


if __name__ == "__main__":
    unittest.main()
