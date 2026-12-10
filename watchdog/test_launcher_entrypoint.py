import re
import unittest
from pathlib import Path
from unittest import mock

import launcher_pin


class LauncherEntrypointTests(unittest.TestCase):
    def test_manual_entrypoint_gates_then_calls_durable_chain(self):
        script = (Path(__file__).resolve().parents[1] / "start_engine_ui.ps1").read_text(encoding="utf-8")
        repo = re.search(r"(?m)^\$Repo = '([^']+)'$", script).group(1)
        self.assertEqual(Path(repo), launcher_pin.PINNED_REPO)
        self.assertIn("$env:HL_LEADER_NETWORK = 'mainnet'", script)
        self.assertIn("$env:HL_FOLLOWER_NETWORK = 'testnet'", script)
        self.assertIn("HL_FOLLOWER_NETWORK must be testnet", script)
        self.assertIn("$env:HL_LIVE_AUDIT_DIR = $AuditDir", script)
        self.assertIn("$env:HL_LIVE_ENV_FILE = $EnvFile", script)
        self.assertNotIn("CONVERGE", script)
        self.assertIn("hl-prod-base", script)
        self.assertIn("$DurableLauncher = ", script)
        self.assertLess(script.index("& $Python $PinCheck"), script.index("& $DurableLauncher"))
        self.assertNotIn("Start-Process", script)

    def test_manual_entrypoint_pins_live_config_and_checks_before_chain(self):
        script = (Path(__file__).resolve().parents[1] / "start_engine_ui.ps1").read_text(encoding="utf-8")
        self.assertIn("$env:HL_LIVE_CONFIG_FILE = $LiveConfig", script)
        self.assertIn("HL_LIVE_CONFIG_FILE does not match", script)
        self.assertIn("$PinCheck --check $CorePath $DataDir $AuditDir", script)
        self.assertIn("$LiveConfig", script[script.index("& $Python $PinCheck"):script.index("& $Python $PinCheck") + 200])

    def test_script_live_config_resolves_to_core_dir_and_passes_pin_check(self):
        script = (Path(__file__).resolve().parents[1] / "start_engine_ui.ps1").read_text(encoding="utf-8")
        self.assertIn("$LiveConfig = Join-Path $CoreDir 'live_config.json'", script)
        computed = launcher_pin.PINNED_CORE_DIR / "live_config.json"
        self.assertEqual(computed, launcher_pin.PINNED_LIVE_CONFIG)
        with mock.patch.object(launcher_pin, "durable_launcher_problem", return_value=None), \
             mock.patch.object(launcher_pin, "_file_exists", return_value=True), \
             mock.patch.object(launcher_pin, "_dir_exists", return_value=True), \
             mock.patch.object(launcher_pin, "_sha256_file", return_value=launcher_pin.PINNED_CORE_SHA256), \
             mock.patch.object(launcher_pin, "scheduler_evidence", return_value={"status": "FOUND"}), \
             mock.patch.object(launcher_pin, "__file__", str(launcher_pin.PINNED_REPO / "watchdog" / "launcher_pin.py")), \
             mock.patch.object(launcher_pin.importlib, "import_module", return_value=object()):
            launcher_pin.validate_runtime(
                python_path=launcher_pin.PINNED_PYTHON, version=(3, 14, 0), core_path=launcher_pin.PINNED_CORE,
                data_dir=launcher_pin.PINNED_DATA_DIR, audit_dir=launcher_pin.PINNED_AUDIT_DIR,
                env_file=launcher_pin.PINNED_ENV_FILE, live_config=computed,
            )

    def test_script_reads_durable_launcher_path_and_hash_from_config(self):
        script = (Path(__file__).resolve().parents[1] / "start_engine_ui.ps1").read_text(encoding="utf-8")
        self.assertIn("launcher_config.json", script)
        self.assertIn("ConvertFrom-Json", script)
        self.assertIn("$DurableLauncher = $cfg.durable_launcher.path", script)
        self.assertNotIn("Join-Path $Repo 'start_testnet_durable.ps1'", script)


if __name__ == "__main__":
    unittest.main()
