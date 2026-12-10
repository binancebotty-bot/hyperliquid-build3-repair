import re
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
