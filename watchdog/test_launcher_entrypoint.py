import unittest
from pathlib import Path
from unittest import mock



class LauncherEntrypointTests(unittest.TestCase):
    def test_manual_entrypoint_checks_pin_before_durable_chain(self):
        script = (Path(__file__).resolve().parents[1] / "start_engine_ui.ps1").read_text(encoding="utf-8")
        self.assertLess(script.index("& $Python $PinCheck"), script.index("& $DurableLauncher"))
        self.assertNotIn("Start-Process", script)

    def test_script_reads_durable_launcher_path_and_hash_from_config(self):
        script = (Path(__file__).resolve().parents[1] / "start_engine_ui.ps1").read_text(encoding="utf-8")
        self.assertIn("launcher_config.json", script)
        self.assertIn("$DurableLauncher = $cfg.durable_launcher.path", script)


if __name__ == "__main__":
    unittest.main()
