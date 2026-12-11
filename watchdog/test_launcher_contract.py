import unittest
from pathlib import Path
from unittest import mock

import run_watchdog


ROOT = Path(__file__).resolve().parents[1]


class LauncherContractTests(unittest.TestCase):
    def test_manual_launcher_checks_pin_before_ui_invocation(self):
        script = (ROOT / "start_engine_ui.ps1").read_text(encoding="utf-8")
        check = script.index("& $Python $PinCheck --check $CorePath $DataDir")
        launch = script.index("& $DurableLauncher")
        self.assertLess(check, launch)
        self.assertIn("$Python = 'C:\\Users\\wigmore\\lanes\\_py314\\python.exe'", script)

    def test_watchdog_refuses_runtime_mismatch_before_scheduler_work(self):
        from launcher_pin import LauncherPinError

        with mock.patch.object(
            run_watchdog,
            "validate_current_runtime",
            side_effect=LauncherPinError("Python version mismatch"),
        ), mock.patch.object(run_watchdog, "write_once") as write_once, mock.patch.object(
            run_watchdog.time, "sleep"
        ) as sleep:
            result = run_watchdog.main(["run_watchdog.py", "pinned-audit"])

        self.assertEqual(result, 2)
        write_once.assert_not_called()
        sleep.assert_not_called()

    def test_watchdog_usage_names_pinned_interpreter(self):
        source = (ROOT / "watchdog" / "run_watchdog.py").read_text(encoding="utf-8")
        self.assertIn(r"C:\Users\wigmore\lanes\_py314\python.exe", source)
        self.assertNotIn("Usage: python run_watchdog.py", source)


if __name__ == "__main__":
    unittest.main()
