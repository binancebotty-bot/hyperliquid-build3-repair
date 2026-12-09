import unittest

import launcher_pin


class LauncherPinTests(unittest.TestCase):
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
        launcher_pin.validate_runtime(**self.valid_runtime())

    def test_rejects_wrong_python_path(self):
        runtime = self.valid_runtime()
        runtime["python_path"] = r"C:\Python\python.exe"
        with self.assertRaises(launcher_pin.LauncherPinError):
            launcher_pin.validate_runtime(**runtime)

    def test_rejects_wrong_python_version(self):
        runtime = self.valid_runtime()
        runtime["version"] = (3, 13, 9)
        with self.assertRaises(launcher_pin.LauncherPinError):
            launcher_pin.validate_runtime(**runtime)

    def test_accepts_pythonw_paired_with_pinned_interpreter(self):
        runtime = self.valid_runtime()
        runtime["python_path"] = launcher_pin.PINNED_PYTHONW
        launcher_pin.validate_runtime(**runtime)

    def test_rejects_pythonw_with_runtime_version_different_from_pin(self):
        runtime = self.valid_runtime()
        runtime["python_path"] = launcher_pin.PINNED_PYTHONW
        runtime["version"] = (3, 13, 9)
        with self.assertRaisesRegex(launcher_pin.LauncherPinError, "Python version mismatch"):
            launcher_pin.validate_runtime(**runtime)

    def test_rejects_wrong_core_or_data_paths(self):
        for key in ("core_path", "data_dir", "audit_dir", "env_file"):
            with self.subTest(key=key):
                runtime = self.valid_runtime()
                runtime[key] = r"C:\unexpected\path"
                with self.assertRaises(launcher_pin.LauncherPinError):
                    launcher_pin.validate_runtime(**runtime)


if __name__ == "__main__":
    unittest.main()
