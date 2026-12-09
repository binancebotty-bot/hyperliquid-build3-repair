import hashlib
import unittest
from unittest import mock

import launcher_pin


class CoreHashPinTests(unittest.TestCase):
    def test_pinned_hash_matches_engine_core(self):
        expected = launcher_pin.PINNED_CORE_SHA256
        actual = hashlib.sha256(launcher_pin.PINNED_CORE.read_bytes()).hexdigest()
        self.assertEqual(actual, expected)

    def test_runtime_refuses_core_hash_mismatch(self):
        runtime = {
            "python_path": launcher_pin.PINNED_PYTHON,
            "version": launcher_pin.PINNED_VERSION,
            "core_path": launcher_pin.PINNED_CORE,
            "data_dir": launcher_pin.PINNED_DATA_DIR,
            "audit_dir": launcher_pin.PINNED_AUDIT_DIR,
            "env_file": launcher_pin.PINNED_ENV_FILE,
        }
        with mock.patch.object(launcher_pin, "PINNED_CORE_SHA256", "0" * 64, create=True):
            with self.assertRaisesRegex(launcher_pin.LauncherPinError, "core hash mismatch"):
                launcher_pin.validate_runtime(**runtime)


if __name__ == "__main__":
    unittest.main()
