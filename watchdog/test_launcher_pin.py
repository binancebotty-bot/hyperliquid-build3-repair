import unittest
import importlib.util
from unittest import mock


launcher_pin = None
if importlib.util.find_spec("launcher_pin") is not None:
    import launcher_pin


class LauncherPinTests(unittest.TestCase):
    def require_pin(self):
        self.assertIsNotNone(launcher_pin, "fail-closed launcher pin helper is missing")

    def valid_runtime(self):
        self.require_pin()
        return {
            "python_path": launcher_pin.PINNED_PYTHON,
            "version": (3, 14, 0),
            "core_path": launcher_pin.PINNED_CORE,
            "data_dir": launcher_pin.PINNED_DATA_DIR,
            "audit_dir": launcher_pin.PINNED_AUDIT_DIR,
            "env_file": launcher_pin.PINNED_ENV_FILE,
        }

    def test_accepts_exact_runtime_pin(self):
        self.require_pin()
        module_path = launcher_pin.PINNED_REPO / "watchdog" / "launcher_pin.py"
        with mock.patch.object(launcher_pin, "__file__", str(module_path)):
            launcher_pin.validate_runtime(**self.valid_runtime())

    def test_rejects_wrong_full_interpreter_path(self):
        self.require_pin()
        runtime = self.valid_runtime()
        runtime["python_path"] = r"C:\Python314\python.exe"
        with self.assertRaises(launcher_pin.LauncherPinError):
            launcher_pin.validate_runtime(**runtime)

    def test_rejects_any_python_version_other_than_3140(self):
        self.require_pin()
        for version in ((3, 13, 9), (3, 14, 1)):
            with self.subTest(version=version):
                runtime = self.valid_runtime()
                runtime["version"] = version
                with self.assertRaises(launcher_pin.LauncherPinError):
                    launcher_pin.validate_runtime(**runtime)

    def test_rejects_core_or_data_path_mismatch(self):
        self.require_pin()
        for key in ("core_path", "data_dir"):
            with self.subTest(key=key):
                runtime = self.valid_runtime()
                runtime[key] = r"C:\unexpected\path"
                with self.assertRaises(launcher_pin.LauncherPinError):
                    launcher_pin.validate_runtime(**runtime)

    def test_rejects_audit_or_env_path_mismatch(self):
        for key in ("audit_dir", "env_file"):
            with self.subTest(key=key):
                runtime = self.valid_runtime()
                runtime[key] = r"C:\unexpected\path"
                with self.assertRaises(launcher_pin.LauncherPinError):
                    launcher_pin.validate_runtime(**runtime)


if __name__ == "__main__":
    unittest.main()
