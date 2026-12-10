import hashlib
import unittest
from pathlib import Path
from unittest import mock

import launcher_pin


REPO_CORE = Path(__file__).resolve().parents[1] / "_archive" / "hl_stage2" / "HL_Live_Copy_Service_Core.py"


class CoreHashPinTests(unittest.TestCase):
    def test_pinned_hash_matches_repo_engine_core(self):
        actual = hashlib.sha256(REPO_CORE.read_bytes()).hexdigest()
        self.assertEqual(actual, launcher_pin.PINNED_CORE_SHA256)

    def test_runtime_refuses_core_hash_mismatch(self):
        runtime = {
            "python_path": launcher_pin.PINNED_PYTHON,
            "version": launcher_pin.PINNED_VERSION,
            "core_path": launcher_pin.PINNED_CORE,
            "data_dir": launcher_pin.PINNED_DATA_DIR,
            "audit_dir": launcher_pin.PINNED_AUDIT_DIR,
            "env_file": launcher_pin.PINNED_ENV_FILE,
            "live_config": launcher_pin.PINNED_LIVE_CONFIG,
        }
        module_path = launcher_pin.PINNED_REPO / "watchdog" / "launcher_pin.py"
        with mock.patch.object(launcher_pin, "_file_exists", return_value=True), \
             mock.patch.object(launcher_pin, "_dir_exists", return_value=True), \
             mock.patch.object(launcher_pin, "_sha256_file", return_value="0" * 64), \
             mock.patch.object(launcher_pin, "sdk_identity", return_value={}), \
             mock.patch.object(launcher_pin, "scheduler_evidence", return_value={"status": "FOUND"}), \
             mock.patch.object(launcher_pin, "__file__", str(module_path)):
            with self.assertRaisesRegex(launcher_pin.LauncherPinError, "core hash mismatch"):
                launcher_pin.validate_runtime(**runtime)


if __name__ == "__main__":
    unittest.main()
