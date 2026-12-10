"""Launcher identity: the watchdog starts, and the one fail-closed rule is the core hash.

No machine paths, interpreter paths, scheduler state or durable-launcher hash are required. The running setup is read
from the launcher's own environment and recorded. Run: python -m pytest -q test_launcher_identity.py
"""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import launcher_pin
import run_watchdog


class LauncherIdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="launcher_identity_"))
        self.core = self.tmp / "HL_Live_Copy_Service_Core.py"
        self.core.write_bytes(b"core bytes")
        self.live = self.tmp / "live_config.json"  # deliberately not created: the watchdog must not require it
        self.env = mock.patch.dict(os.environ, {launcher_pin.LIVE_CONFIG_ENV: str(self.live)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def core_hash(self, data=b"core bytes"):
        return mock.patch.object(launcher_pin, "_sha256_file", return_value=launcher_pin.PINNED_CORE_SHA256 if data == b"core bytes" else "0" * 64)

    def test_matching_core_starts_without_any_machine_path_or_scheduler(self):
        with mock.patch.object(launcher_pin, "_sha256_file", return_value=launcher_pin.PINNED_CORE_SHA256), \
             mock.patch.object(launcher_pin.sys, "executable", "/some/other/python"), \
             mock.patch.object(launcher_pin.sys, "version_info", (3, 13, 9)):
            identity = launcher_pin.runtime_identity(self.tmp / "audit", None, self.core)
        self.assertEqual(identity["core_sha256"], launcher_pin.PINNED_CORE_SHA256)
        self.assertEqual(identity["live_config"], str(self.live))
        self.assertEqual(identity["python"], "/some/other/python")

    def test_live_config_path_comes_from_the_launcher_environment(self):
        other = self.tmp / "elsewhere" / "live.json"
        with mock.patch.dict(os.environ, {launcher_pin.LIVE_CONFIG_ENV: str(other)}), \
             mock.patch.object(launcher_pin, "_sha256_file", return_value=launcher_pin.PINNED_CORE_SHA256):
            identity = launcher_pin.runtime_identity(self.tmp / "audit", None, self.core)
        self.assertEqual(identity["live_config"], str(other))

    def test_core_hash_mismatch_is_the_fail_closed_rule(self):
        with mock.patch.object(launcher_pin, "_sha256_file", return_value="0" * 64):
            with self.assertRaisesRegex(launcher_pin.LauncherPinError, "core hash mismatch"):
                launcher_pin.runtime_identity(self.tmp / "audit", None, self.core)

    def test_missing_core_refuses(self):
        with self.assertRaisesRegex(launcher_pin.LauncherPinError, "core file missing"):
            launcher_pin.runtime_identity(self.tmp / "audit", None, self.tmp / "absent.py")

    def test_missing_sdk_is_recorded_not_refused(self):
        with mock.patch.object(launcher_pin, "_sha256_file", return_value=launcher_pin.PINNED_CORE_SHA256), \
             mock.patch.object(launcher_pin.importlib, "import_module", side_effect=ImportError("no sdk")):
            identity = launcher_pin.runtime_identity(self.tmp / "audit", None, self.core)
        self.assertTrue(all(v.startswith("UNAVAILABLE") for v in identity["sdk"].values()))

    def test_watchdog_does_not_refuse_on_python_version(self):
        stderr = io.StringIO()
        with mock.patch.object(run_watchdog, "validate_current_runtime", return_value={}) as validate, \
             mock.patch.object(run_watchdog, "_acquire_instance_lock", return_value=None), \
             mock.patch.object(launcher_pin.sys, "version_info", (3, 13, 9)), \
             contextlib.redirect_stderr(stderr):
            result = run_watchdog.main(["run_watchdog.py", str(self.tmp / "audit")])
        validate.assert_called_once()
        self.assertEqual(result, 3)  # got past the runtime check to the lock
        self.assertNotIn("refused", stderr.getvalue())

    def test_no_machine_paths_in_the_pin_module(self):
        source = Path(launcher_pin.__file__).read_text(encoding="utf-8")
        self.assertNotIn("C:\\", source)
        self.assertNotIn("Users", source)
        self.assertNotIn("schtasks", source)


if __name__ == "__main__":
    unittest.main()
