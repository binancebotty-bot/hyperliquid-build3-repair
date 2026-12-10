import re
import unittest
from pathlib import Path

import launcher_pin


class LauncherEntrypointTests(unittest.TestCase):
    def test_manual_entrypoint_uses_pinned_repo_and_testnet_data(self):
        script = (Path(__file__).resolve().parents[1] / "start_engine_ui.ps1").read_text(encoding="utf-8")
        repo = re.search(r"(?m)^\$Repo = '([^']+)'$", script).group(1)
        self.assertEqual(Path(repo), launcher_pin.PINNED_REPO)
        self.assertIn("$env:HL_LEADER_NETWORK = 'testnet'", script)
        self.assertIn("$env:HL_FOLLOWER_NETWORK = 'testnet'", script)
        self.assertIn("$env:HL_LIVE_AUDIT_DIR = $AuditDir", script)
        self.assertIn("$env:HL_LIVE_ENV_FILE = [IO.Path]::GetFullPath($EnvFile)", script)
        self.assertLess(script.index("& $Python $PinCheck"), script.index("Start-Process"))

    def test_manual_entrypoint_pins_live_config_checks_then_spawns_engine_ui_and_watchdog(self):
        script = (Path(__file__).resolve().parents[1] / "start_engine_ui.ps1").read_text(encoding="utf-8")
        self.assertIn("$env:HL_LIVE_CONFIG_FILE = $LiveConfig", script)
        self.assertIn("HL_LIVE_CONFIG_FILE does not match", script)
        self.assertIn("$PinCheck --check $CorePath $DataDir $AuditDir", script)
        self.assertIn("$LiveConfig", script[script.index("& $Python $PinCheck"):script.index("& $Python $PinCheck") + 200])
        check = script.index("& $Python $PinCheck")
        first_spawn = script.index("Start-Process")
        self.assertLess(check, first_spawn)
        self.assertIn("-WindowStyle Hidden", script)
        self.assertIn("pythonw.exe", script)
        self.assertGreaterEqual(script.count("Start-Process"), 3)
        self.assertIn("run_watchdog.py", script)
        self.assertIn("HL_Copy_App_SSOT:app", script)
        self.assertIn("HL_Live_Copy_Service_Core.py", script)


if __name__ == "__main__":
    unittest.main()
