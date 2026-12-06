"""Tests for the supervisor. Written red-first: they were run and failed before the supervisor code was changed to satisfy them.
Nothing here starts an engine or touches the exchange. Windows-only tests skip cleanly elsewhere."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hl_supervisor as hs  # noqa: E402

# The live CommandLine names the interpreter by its full path (Win32_Process, pid 24908).
LIVE_ENGINE_ARGV = [r"C:\Users\wigmore\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe", "HL_Live_Copy_Service_Core.py",
                    "--loop", "--ws", "--poll-live", "--poll-copy", "--reconcile-exchange"]
WINDOWS = os.name == "nt"


def svc(name="engine", last_start=0.0, restarts=None):
    return hs.Service(name, argv=LIVE_ENGINE_ARGV if name == "engine" else hs.ui_argv("python.exe"),
                      cwd=".", pid_file="p", max_per_hour=3 if name == "engine" else 12,
                      restarts=list(restarts or []), last_start=last_start)


class ArgvIsTheLiveCommandLine(unittest.TestCase):
    def test_engine_argv_flags_match_live_engine_exactly(self):
        # Live CommandLine read from Win32_Process on 2026-12-06 (pid 24908):
        # pythonw.exe HL_Live_Copy_Service_Core.py --loop --ws --poll-live --poll-copy --reconcile-exchange
        pyw, _ = hs.interpreters()
        self.assertEqual(hs.engine_argv(pyw)[1:], LIVE_ENGINE_ARGV[1:])

    def test_cmdline_must_contain_every_flag_not_just_the_filename(self):
        self.assertTrue(hs.cmdline_matches(
            'pythonw.exe "C:\\x\\HL_Live_Copy_Service_Core.py" --loop --ws --poll-live --poll-copy --reconcile-exchange',
            LIVE_ENGINE_ARGV))
        self.assertFalse(hs.cmdline_matches(
            'pythonw.exe HL_Live_Copy_Service_Core.py --loop --ws --poll-live --poll-copy',  # missing --reconcile-exchange
            LIVE_ENGINE_ARGV))
        self.assertFalse(hs.cmdline_matches("python.exe HL_Live_Copy_Service_Core.py --once", LIVE_ENGINE_ARGV))


class Decide(unittest.TestCase):
    def test_running_service_is_left_alone(self):
        self.assertEqual(hs.decide(svc(), True, 1000.0, False).kind, "NONE")

    def test_dead_engine_restarts_when_no_other_lock_holder(self):
        self.assertEqual(hs.decide(svc(), False, 1000.0, False).kind, "START")

    def test_engine_never_starts_while_another_engine_holds_the_lock(self):
        self.assertEqual(hs.decide(svc(), False, 1000.0, True).kind, "SKIP_LOCK_HELD")

    def test_lock_holder_does_not_block_the_ui(self):
        self.assertEqual(hs.decide(svc("ui"), False, 1000.0, True).kind, "START")

    def test_backoff_between_restarts(self):
        self.assertEqual(hs.decide(svc(last_start=1000.0), False, 1005.0, False).kind, "SKIP_BACKOFF")
        self.assertEqual(hs.decide(svc(last_start=1000.0), False, 1000.0 + hs.RESTART_BACKOFF_S, False).kind, "START")

    def test_engine_capped_at_three_restarts_per_hour_then_alarm(self):
        now = 10000.0
        three = [now - 600 * i for i in range(1, 4)]
        self.assertEqual(hs.decide(svc(restarts=three[:2]), False, now, False).kind, "START")
        self.assertEqual(hs.decide(svc(restarts=three), False, now, False).kind, "ALARM")

    def test_ui_capped_at_twelve_per_hour(self):
        now = 10000.0
        twelve = [now - 60 * i for i in range(1, 13)]
        self.assertEqual(hs.decide(svc("ui", restarts=twelve), False, now, False).kind, "ALARM")

    def test_old_restarts_do_not_count(self):
        now = 10000.0
        old = [now - 7200 - i for i in range(10)]
        self.assertEqual(hs.decide(svc(restarts=old), False, now, False).kind, "START")

    def test_alarm_is_sticky_until_a_human_clears_it(self):
        with tempfile.TemporaryDirectory() as d:
            alarm = Path(d) / "alarm.json"
            hs.set_alarm(alarm, "engine", "3 restarts in the last hour")
            self.assertEqual(hs.decide(svc(), False, 1e9, False, alarm_file=alarm).kind, "ALARM")
            self.assertEqual(hs.decide(svc(), True, 1e9, False, alarm_file=alarm).kind, "NONE")  # running is fine
            hs.clear_alarm(alarm)
            self.assertEqual(hs.decide(svc(), False, 1e9, False, alarm_file=alarm).kind, "START")


class AuditRecords(unittest.TestCase):
    def test_exit_after_start_is_audited_with_return_code(self):
        rec = hs.exit_record("engine", returncode=1, started_at=1000.0, now=1005.0)
        self.assertEqual(rec["action"], "EXITED_AFTER_START")
        self.assertEqual(rec["returncode"], 1)
        self.assertEqual(rec["lived_s"], 5)

    def test_start_record_says_started_not_yet_proven_alive(self):
        rec = hs.start_record("engine", pid=123, reason="not running")
        self.assertEqual(rec["action"], "START")
        self.assertEqual(rec["alive_checked"], False)


class HolderIdentification(unittest.TestCase):
    def test_fallback_finds_engine_by_command_line_when_sidecar_missing(self):
        rows = [(10, "pythonw.exe HL_Live_Copy_Service_Core.py --loop --ws --poll-live --poll-copy --reconcile-exchange"),
                (11, "python.exe -m uvicorn HL_Copy_App_SSOT:app")]
        self.assertEqual(hs.engine_pids_from_process_rows(rows, own_pid=99), [10])

    def test_own_pid_and_supervisor_are_not_counted_as_engines(self):
        rows = [(99, "pythonw.exe hl_supervisor.py HL_Live_Copy_Service_Core.py"), (10, "pythonw.exe HL_Live_Copy_Service_Core.py --loop")]
        self.assertEqual(hs.engine_pids_from_process_rows(rows, own_pid=99), [10])


class ChildEnvironment(unittest.TestCase):
    # Live engine (pid 24908) HL_* environment, read with tools/supervisor/dump_env.py: exactly HL_ENABLE_LIVE_SEND=0.
    LIVE_HL = {"HL_ENABLE_LIVE_SEND": "0"}

    def test_child_env_is_an_explicit_allowlist(self):
        base = {"PATH": "p", "SystemRoot": "C:\\Windows", "HL_LIVE_HL_PRIVATE_KEY": "SECRET", "RANDOM_VAR": "x",
                "HL_LEADER_NETWORK": "mainnet"}
        env = hs.child_env(base)
        self.assertNotIn("HL_LIVE_HL_PRIVATE_KEY", env)  # keys never handed to the supervisor's children
        self.assertNotIn("RANDOM_VAR", env)
        self.assertEqual(env["PATH"], "p")

    def test_child_hl_env_equals_the_live_engine_hl_env(self):
        base = {"PATH": "p", "HL_LEADER_NETWORK": "mainnet", "HL_LIVE_HOT_SEND_WORKERS": "12", "HL_ENABLE_LIVE_SEND": "1"}
        hl = {k: v for k, v in hs.child_env(base).items() if k.upper().startswith("HL_")}
        self.assertEqual(hl, self.LIVE_HL)  # pinned to what is running now, not what the shell happened to have

    def test_live_comparison_reports_mismatch(self):
        self.assertTrue(hs.hl_env_matches_live(self.LIVE_HL, dict(self.LIVE_HL)))
        self.assertFalse(hs.hl_env_matches_live({"HL_ENABLE_LIVE_SEND": "1"}, self.LIVE_HL))
        self.assertFalse(hs.hl_env_matches_live({}, self.LIVE_HL))


class InterpreterPaths(unittest.TestCase):
    def test_interpreters_are_resolved_from_this_python_and_absolute(self):
        # Resolved at start from sys.executable's folder (not hard-coded), so scheduled tasks never rely on PATH.
        pyw, py = hs.interpreters()
        self.assertTrue(os.path.isabs(pyw) and os.path.isabs(py))
        self.assertTrue(pyw.lower().endswith("pythonw.exe") and py.lower().endswith("python.exe"))
        self.assertTrue(os.path.exists(pyw) and os.path.exists(py))
        self.assertEqual(Path(pyw).parent, Path(sys.executable).resolve().parent)

    def test_built_argv_uses_resolved_interpreter_and_live_flags(self):
        pyw, py = hs.interpreters()
        self.assertEqual(hs.engine_argv(pyw)[0], pyw)
        self.assertEqual(hs.engine_argv(pyw)[1:], LIVE_ENGINE_ARGV[1:])
        self.assertEqual(hs.ui_argv(py)[0], py)


class InterpreterFailureIsVisible(unittest.TestCase):
    def test_missing_interpreter_raises_for_an_explicit_path(self):
        with self.assertRaises(RuntimeError):
            hs.interpreters(Path(tempfile.gettempdir()) / "no_such_folder_hl" / "python.exe")

    def test_missing_interpreter_writes_audit_row_and_sticky_alarm_then_returns_none(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            got = hs.resolve_or_alarm(state, Path(d) / "missing" / "python.exe")
            self.assertIsNone(got)
            rows = [json.loads(l) for l in (state / "supervisor_audit.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(rows[-1]["action"], "INTERPRETERS_MISSING")
            self.assertTrue((state / "alarm.json").exists())  # sticky: a human must clear it

    def test_present_interpreters_return_pair_and_write_no_alarm(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            got = hs.resolve_or_alarm(state, Path(sys.executable))
            self.assertIsNotNone(got)
            self.assertFalse((state / "alarm.json").exists())


class AdoptRunningService(unittest.TestCase):
    def test_running_ui_is_adopted_not_started_twice(self):
        rows = [(41, "python.exe -m uvicorn HL_Copy_App_SSOT:app --host 127.0.0.1 --port 8000")]
        self.assertEqual(hs.pids_matching_argv(rows, hs.ui_argv("python.exe"), own_pid=99), [41])

    def test_adoption_ignores_unrelated_and_own_processes(self):
        rows = [(99, "python.exe -m uvicorn HL_Copy_App_SSOT:app --host 127.0.0.1 --port 8000"),
                (42, "python.exe -m uvicorn other:app --port 9000")]
        self.assertEqual(hs.pids_matching_argv(rows, hs.ui_argv("python.exe"), own_pid=99), [])


class LogRotation(unittest.TestCase):
    def test_big_log_is_rotated_before_start(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "engine.stdout.log"
            log.write_bytes(b"x" * 100)
            hs.rotate_if_big(log, max_bytes=50)
            self.assertFalse(log.exists())
            self.assertTrue((Path(d) / "engine.stdout.log.1").exists())


@unittest.skipUnless(WINDOWS, "named mutex is Windows-only")
class SingleSupervisor(unittest.TestCase):
    def test_singleton_is_machine_wide_global_namespace(self):
        # Local\ is per logon session; a scheduled task and a manual run would not see each other.
        self.assertTrue(hs.SINGLETON_NAME.startswith("Global\\"))

    def test_second_supervisor_lock_is_refused(self):
        name = "Global\\hl_supervisor_test_%d" % os.getpid()
        first = hs.acquire_singleton(name)
        try:
            self.assertIsNotNone(first)
            self.assertIsNone(hs.acquire_singleton(name))
        finally:
            hs.release_singleton(first)


if __name__ == "__main__":
    unittest.main()
