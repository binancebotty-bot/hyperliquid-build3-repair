import contextlib
import importlib
import os
from pathlib import Path
import types
import unittest
from unittest import mock

import launcher_pin


STUB_SDK = types.SimpleNamespace(__file__=r"C:\stub\site-packages\hyperliquid\exchange.py")


def schtasks(csv_stdout, action=r"C:\Users\wigmore\hyperliquid-testnet-83863ed1\start_engine_ui.ps1", returncode=0):
    """Fake schtasks: CSV query answers with csv_stdout, LIST (/v) query answers with the action."""
    def run(args, **kwargs):
        if "LIST" in args:
            return types.SimpleNamespace(returncode=returncode, stdout=f"Task To Run:  {action}\n", stderr="")
        return types.SimpleNamespace(returncode=returncode, stdout=csv_stdout, stderr="")
    return run


class LauncherPinTests(unittest.TestCase):
    """Runs on any OS: the Windows tree, file hashes and SDK imports are stubbed."""

    def stubs(self, present=True, data_present=True, core_sha=None, sdk=True):
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.dict(os.environ, {"HL_SCHEDULER_TASK": "hl_engine"}))
        stack.enter_context(mock.patch.object(launcher_pin.subprocess, "run", side_effect=schtasks('"hl_engine","N/A","Ready"\n')))
        stack.enter_context(mock.patch.object(launcher_pin, "durable_launcher_problem", return_value=None))
        stack.enter_context(mock.patch.object(launcher_pin, "_file_exists", return_value=present))
        stack.enter_context(mock.patch.object(launcher_pin, "_dir_exists", return_value=data_present))
        stack.enter_context(
            mock.patch.object(launcher_pin, "_sha256_file", return_value=core_sha or launcher_pin.PINNED_CORE_SHA256)
        )
        if sdk:
            stack.enter_context(mock.patch.object(importlib, "import_module", return_value=STUB_SDK))
        return stack

    def validate(self, runtime, **stub_kwargs):
        module_path = launcher_pin.PINNED_REPO / "watchdog" / "launcher_pin.py"
        with self.stubs(**stub_kwargs), mock.patch.object(launcher_pin, "__file__", str(module_path)):
            return launcher_pin.validate_runtime(**runtime)

    def valid_runtime(self):
        return {
            "python_path": launcher_pin.PINNED_PYTHON,
            "version": (3, 14, 0),
            "core_path": launcher_pin.PINNED_CORE,
            "data_dir": launcher_pin.PINNED_DATA_DIR,
            "audit_dir": launcher_pin.PINNED_AUDIT_DIR,
            "env_file": launcher_pin.PINNED_ENV_FILE,
            "live_config": launcher_pin.PINNED_LIVE_CONFIG,
        }

    def test_accepts_exact_runtime_pin(self):
        self.validate(self.valid_runtime())

    def test_rejects_wrong_python_path(self):
        runtime = self.valid_runtime()
        runtime["python_path"] = r"C:\Python\python.exe"
        with self.assertRaises(launcher_pin.LauncherPinError):
            self.validate(runtime)

    def test_rejects_wrong_python_version(self):
        runtime = self.valid_runtime()
        runtime["version"] = (3, 13, 9)
        with self.assertRaises(launcher_pin.LauncherPinError):
            self.validate(runtime)

    def test_accepts_pythonw_paired_with_pinned_interpreter(self):
        runtime = self.valid_runtime()
        runtime["python_path"] = launcher_pin.PINNED_PYTHONW
        self.validate(runtime)

    def test_rejects_pythonw_with_runtime_version_different_from_pin(self):
        runtime = self.valid_runtime()
        runtime["python_path"] = launcher_pin.PINNED_PYTHONW
        runtime["version"] = (3, 13, 9)
        with self.assertRaisesRegex(launcher_pin.LauncherPinError, "Python version mismatch"):
            self.validate(runtime)

    def test_rejects_wrong_core_or_data_paths(self):
        for key in ("core_path", "data_dir", "audit_dir", "env_file", "live_config"):
            with self.subTest(key=key):
                runtime = self.valid_runtime()
                runtime[key] = r"C:\unexpected\path"
                with self.assertRaises(launcher_pin.LauncherPinError):
                    self.validate(runtime)

    def test_refuses_when_effective_data_directory_is_missing(self):
        with self.assertRaisesRegex(launcher_pin.LauncherPinError, "effective data directory is missing"):
            self.validate(self.valid_runtime(), data_present=False)

    def test_refuses_when_pinned_core_file_is_missing(self):
        with self.assertRaisesRegex(launcher_pin.LauncherPinError, "engine or UI file is missing"):
            self.validate(self.valid_runtime(), present=False)

    def test_refuses_core_hash_mismatch(self):
        with self.assertRaisesRegex(launcher_pin.LauncherPinError, "core hash mismatch"):
            self.validate(self.valid_runtime(), core_sha="0" * 64)

    def test_rejects_runtime_when_hyperliquid_sdk_import_is_unavailable(self):
        with mock.patch.object(
            importlib,
            "import_module",
            side_effect=[object(), ImportError("hyperliquid.exchange")],
        ):
            with self.assertRaisesRegex(launcher_pin.LauncherPinError, "SDK unavailable: hyperliquid.exchange"):
                self.validate(self.valid_runtime(), sdk=False)

    def test_sdk_identity_records_where_each_module_loaded_from(self):
        identity = self.validate(self.valid_runtime())
        self.assertEqual(set(identity), set(launcher_pin.REQUIRED_SDK_MODULES))
        self.assertEqual(identity["hyperliquid.exchange"], STUB_SDK.__file__)

    def test_refuses_when_live_config_is_not_the_pinned_path(self):
        runtime = self.valid_runtime()
        runtime["live_config"] = r"C:\unexpected\live_config.json"
        with self.assertRaisesRegex(launcher_pin.LauncherPinError, "live config path mismatch"):
            self.validate(runtime)

    def test_refuses_when_live_config_file_is_missing(self):
        with self.assertRaisesRegex(launcher_pin.LauncherPinError, "live config file is missing"):
            self.validate(self.valid_runtime(), present=False)

    def test_scheduler_defaults_to_live_guard_task_when_env_unset(self):
        completed = types.SimpleNamespace(returncode=0, stdout='"HL_Copy_Engine_UI_Guard","N/A","Ready"\n', stderr="")
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(launcher_pin.subprocess, "run", side_effect=schtasks(completed.stdout, returncode=completed.returncode)) as run:
            evidence = launcher_pin.scheduler_evidence()
        self.assertEqual(evidence["task"], "HL_Copy_Engine_UI_Guard")
        self.assertEqual(run.call_args.args[0][3], "HL_Copy_Engine_UI_Guard")

    def test_env_file_is_the_watchdog_env_path_pinned_not_read(self):
        self.assertEqual(launcher_pin.PINNED_ENV_FILE, Path(r"C:\Users\wigmore\hl-prod-base\.env.testnet"))

    def test_hash_mode_hashes_any_given_core_path(self):
        import hashlib, tempfile, io, contextlib
        with tempfile.TemporaryDirectory() as tmp:
            core = Path(tmp) / "core.py"
            core.write_bytes(b"print('core')\n")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = launcher_pin.main(["--hash", str(core)])
        self.assertEqual(code, 0)
        self.assertIn(hashlib.sha256(b"print('core')\n").hexdigest(), out.getvalue())

    def test_pins_the_live_pc_tree_and_live_config_location(self):
        self.assertEqual(launcher_pin.PINNED_REPO, Path(r"C:\Users\wigmore\hyperliquid-testnet-83863ed1"))
        self.assertEqual(launcher_pin.PINNED_AUDIT_DIR, launcher_pin.PINNED_CORE_DIR / "hl_live_copy_audit_testnet")
        self.assertEqual(launcher_pin.PINNED_LIVE_CONFIG, launcher_pin.PINNED_CORE_DIR / "live_config.json")
        unproven = {"task": None, "status": "UNPROVEN", "reason": "HL_SCHEDULER_TASK not set"}
        with mock.patch.object(launcher_pin, "scheduler_evidence", return_value=unproven):
            with self.assertRaisesRegex(launcher_pin.LauncherPinError, "scheduler evidence unproven"):
                self.validate(self.valid_runtime())

    def test_scheduler_evidence_queries_schtasks_and_records_state(self):
        completed = types.SimpleNamespace(returncode=0, stdout='"hl_engine","N/A","Running"\n', stderr="")
        with mock.patch.object(launcher_pin.subprocess, "run", side_effect=schtasks(completed.stdout, returncode=completed.returncode)) as run:
            evidence = launcher_pin.scheduler_evidence("hl_engine")
        self.assertEqual(evidence, {"task": "hl_engine", "status": "FOUND", "state": "Running"})
        self.assertEqual(run.call_args.args[0][:3], ["schtasks", "/query", "/tn"])

    def test_scheduler_disabled_task_is_unproven_and_refuses(self):
        completed = types.SimpleNamespace(returncode=0, stdout='"HL_Copy_Engine_UI_Guard","N/A","Disabled"\n', stderr="")
        with mock.patch.object(launcher_pin.subprocess, "run", side_effect=schtasks(completed.stdout, returncode=completed.returncode)):
            evidence = launcher_pin.scheduler_evidence("HL_Copy_Engine_UI_Guard")
        self.assertEqual(evidence["status"], "UNPROVEN")
        self.assertIn("Disabled", evidence["reason"])

    def test_scheduler_ready_and_running_tasks_are_found(self):
        for state in ("Ready", "Running"):
            completed = types.SimpleNamespace(returncode=0, stdout=f'"t","N/A","{state}"\n', stderr="")
            with self.subTest(state=state), mock.patch.object(launcher_pin.subprocess, "run", side_effect=schtasks(completed.stdout, returncode=completed.returncode)):
                self.assertEqual(launcher_pin.scheduler_evidence("t")["status"], "FOUND")

    def test_scheduler_unfound_task_is_unproven(self):
        completed = types.SimpleNamespace(returncode=1, stdout="", stderr="ERROR: not found")
        with mock.patch.object(launcher_pin.subprocess, "run", side_effect=schtasks(completed.stdout, returncode=completed.returncode)):
            self.assertEqual(launcher_pin.scheduler_evidence("missing")["status"], "UNPROVEN")

    def test_scheduler_action_must_point_at_pinned_launcher(self):
        completed = types.SimpleNamespace(returncode=0, stdout='"HL_Copy_Engine_UI_Guard","N/A","Ready"\n', stderr="")
        wrong = schtasks(completed.stdout, action=r"C:\\old\\start_engine_ui.ps1")
        with mock.patch.object(launcher_pin.subprocess, "run", side_effect=wrong):
            evidence = launcher_pin.scheduler_evidence("HL_Copy_Engine_UI_Guard")
        self.assertEqual(evidence["status"], "UNPROVEN")
        self.assertIn("does not point at pinned launcher", evidence["reason"])

    def test_durable_launcher_refuses_until_hash_is_pinned(self):
        with mock.patch.object(launcher_pin, "load_launcher_config", return_value={"durable_launcher": {"path": "x", "sha256": None}}):
            self.assertIn("not pinned", launcher_pin.durable_launcher_problem())

    def test_durable_launcher_hash_mismatch_refuses(self):
        cfg = {"durable_launcher": {"path": "x.ps1", "sha256": "a" * 64}}
        with mock.patch.object(launcher_pin, "load_launcher_config", return_value=cfg), \
             mock.patch.object(launcher_pin, "_file_exists", return_value=True), \
             mock.patch.object(launcher_pin, "_sha256_file", return_value="b" * 64):
            self.assertIn("durable launcher hash mismatch", launcher_pin.durable_launcher_problem())

    def test_durable_launcher_matching_hash_passes(self):
        cfg = {"durable_launcher": {"path": "x.ps1", "sha256": "a" * 64}}
        with mock.patch.object(launcher_pin, "load_launcher_config", return_value=cfg), \
             mock.patch.object(launcher_pin, "_file_exists", return_value=True), \
             mock.patch.object(launcher_pin, "_sha256_file", return_value="a" * 64):
            self.assertIsNone(launcher_pin.durable_launcher_problem())

    def test_live_config_pinned_under_core_dir_not_audit_dir(self):
        self.assertEqual(launcher_pin.PINNED_LIVE_CONFIG, launcher_pin.PINNED_CORE_DIR / "live_config.json")
        self.assertNotEqual(launcher_pin.PINNED_LIVE_CONFIG.parent, launcher_pin.PINNED_AUDIT_DIR)


if __name__ == "__main__":
    unittest.main()
