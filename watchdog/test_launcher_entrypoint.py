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
        self.assertLess(script.index("& $Python $PinCheck"), script.index("& $Python $AppPath"))


if __name__ == "__main__":
    unittest.main()
