import importlib
import unittest
from unittest import mock

import launcher_pin


class LauncherPinTests(unittest.TestCase):
    def validate(self, runtime):
        module_path = launcher_pin.PINNED_REPO / "watchdog" / "launcher_pin.py"
        with mock.patch.object(launcher_pin, "__file__", str(module_path)):
            launcher_pin.validate_runtime(**runtime)

    def valid_runtime(self):
        return {
            "python_path": launcher_pin.PINNED_PYTHON,
            "version": (3, 14, 0),
            "core_path": launcher_pin.PINNED_CORE,
            "data_dir": launcher_pin.PINNED_DATA_DIR,
            "audit_dir": launcher_pin.PINNED_AUDIT_DIR,
            "env_file": launcher_pin.PINNED_ENV_FILE,
        }

    def test_accepts_exact_runtime_pin(self):
        self.validate(self.valid_runtime())

    def test_rejects_wrong_python_path(self):
        runtime = self.valid_runtime()
        runtime["python_path"] = r"C:\Python\python.exe"
        with self.assertRaises(launcher_pin.LauncherPinError):
            self.validate(runtime)

    def test_rejects_wrong_python_version(self):
        runtime = self.valid_runtime()
        runtime["version"] = (3, 13, 9)
        with self.assertRaises(launcher_pin.LauncherPinError):
            self.validate(runtime)

    def test_accepts_pythonw_paired_with_pinned_interpreter(self):
        runtime = self.valid_runtime()
        runtime["python_path"] = launcher_pin.PINNED_PYTHONW
        self.validate(runtime)

    def test_rejects_pythonw_with_runtime_version_different_from_pin(self):
        runtime = self.valid_runtime()
        runtime["python_path"] = launcher_pin.PINNED_PYTHONW
        runtime["version"] = (3, 13, 9)
        with self.assertRaisesRegex(launcher_pin.LauncherPinError, "Python version mismatch"):
            self.validate(runtime)

    def test_rejects_wrong_core_or_data_paths(self):
        for key in ("core_path", "data_dir", "audit_dir", "env_file"):
            with self.subTest(key=key):
                runtime = self.valid_runtime()
                runtime[key] = r"C:\unexpected\path"
                with self.assertRaises(launcher_pin.LauncherPinError):
                    self.validate(runtime)

    def test_rejects_runtime_when_hyperliquid_sdk_import_is_unavailable(self):
        with mock.patch.object(
            importlib,
            "import_module",
            side_effect=[object(), ImportError("hyperliquid.exchange")],
        ):
            with self.assertRaisesRegex(launcher_pin.LauncherPinError, "SDK unavailable: hyperliquid.exchange"):
                self.validate(self.valid_runtime())

if __name__ == "__main__":
    unittest.main()
