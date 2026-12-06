"""Red-first tests for the guard's engine decision. The old guard judged the engine only by copy_poll_state.json, which
can stay stale while a healthy engine runs, so it kept trying to start a second one. The new rule: the engine is alive
when a matching process exists AND its heartbeat (live_service_state.json) is fresh. A live process with a stale
heartbeat is reported, never restarted (the single-engine lock would refuse anyway)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hl_guard as g  # noqa: E402

LIVE = 'pythonw.exe "C:\\Users\\wigmore\\hyperliquid-testnet-83863ed1\\_archive\\hl_stage2\\HL_Live_Copy_Service_Core.py" --loop --ws --poll-live --poll-copy --reconcile-exchange'


class EngineDecision(unittest.TestCase):
    def test_dead_engine_is_started(self):
        self.assertEqual(g.decide_engine(alive=False, heartbeat_age=5.0), "START")

    def test_alive_with_fresh_heartbeat_is_left_alone_even_if_copy_poll_is_stale(self):
        # The bug on 2026-12-06: copy_poll_state.json was 18 min old while the engine was healthy.
        self.assertEqual(g.decide_engine(alive=True, heartbeat_age=3.0), "NONE")

    def test_alive_with_stale_heartbeat_is_reported_not_restarted(self):
        self.assertEqual(g.decide_engine(alive=True, heartbeat_age=g.STALE_S + 1), "HUNG_NO_START")

    def test_alive_with_no_heartbeat_file_is_reported_not_restarted(self):
        self.assertEqual(g.decide_engine(alive=True, heartbeat_age=None), "HUNG_NO_START")


class ProcessMatch(unittest.TestCase):
    def test_live_and_runbook_forms_are_the_engine(self):
        self.assertTrue(g.is_engine_cmdline(LIVE))
        self.assertTrue(g.is_engine_cmdline(RUNBOOK))

    def test_non_engine_processes_that_mention_the_script_are_not_the_engine(self):
        for cmd in [
            "notepad.exe HL_Live_Copy_Service_Core.py --loop",
            'powershell.exe -Command "type HL_Live_Copy_Service_Core.py --loop"',
            "python.exe HL_Live_Copy_Service_Core.py --once",
            "python.exe HL_Live_Copy_Service_Core.py.bak --loop",
            "python.exe OtherEngine.py --loop",
            "python.exe hl_supervisor.py HL_Live_Copy_Service_Core.py --loop",
        ]:
            self.assertFalse(g.is_engine_cmdline(cmd), cmd)

    def test_quoted_interpreter_path_with_spaces_is_the_engine(self):
        self.assertTrue(g.is_engine_cmdline(
            '"C:\\Program Files\\Python\\pythonw.exe" "C:\\hl dir\\HL_Live_Copy_Service_Core.py" --loop --ws'))

    def test_guard_and_unrelated_processes_are_not_engines(self):
        rows = [(1, LIVE), (2, "python.exe hl_guard.py HL_Live_Copy_Service_Core.py --loop --ws --poll-live --poll-copy --reconcile-exchange"),
                (3, "python.exe -m uvicorn HL_Copy_App_SSOT:app")]
        self.assertEqual(g.engine_pids(rows), [1])


RUNBOOK = 'python.exe HL_Live_Copy_Service_Core.py --ws --loop --interval 10 --poll-live --poll-copy'


class RunbookFormAndSidecar(unittest.TestCase):
    def test_runbook_form_engine_is_seen_by_script_name(self):
        # Runbook start (--interval 10, no --reconcile-exchange) must not look like "no engine": that start-loops.
        self.assertEqual(g.engine_pids([(7, RUNBOOK)]), [7])

    def test_script_name_alone_identifies_the_engine_not_the_guard(self):
        self.assertFalse(g.is_engine_cmdline("python.exe hl_guard.py HL_Live_Copy_Service_Core.py"))


class StaleLock(unittest.TestCase):
    def test_lock_older_than_ten_minutes_is_removed(self):
        import tempfile, os, time
        with tempfile.TemporaryDirectory() as d:
            lock = Path(d) / "guard.lock"
            lock.write_text("x")
            old = time.time() - 11 * 60
            os.utime(lock, (old, old))
            self.assertTrue(g.clear_stale_lock(lock))
            self.assertFalse(lock.exists())

    def test_fresh_lock_is_kept(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            lock = Path(d) / "guard.lock"
            lock.write_text("x")
            self.assertFalse(g.clear_stale_lock(lock))
            self.assertTrue(lock.exists())


class ScriptFolder(unittest.TestCase):
    def test_missing_engine_script_is_refused(self):
        self.assertFalse(g.engine_script_present(Path(r"C:\no_such_dir_hl\HL_Live_Copy_Service_Core.py")))

    def test_present_engine_script_is_accepted(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "HL_Live_Copy_Service_Core.py"
            f.write_text("#", encoding="utf-8")
            self.assertTrue(g.engine_script_present(f))


class HungAlarm(unittest.TestCase):
    def test_hung_decision_writes_alarm_and_recovery_clears_it(self):
        self.assertEqual(g.alarm_action("HUNG_NO_START"), "write")
        self.assertEqual(g.alarm_action("NONE"), "clear")
        self.assertIsNone(g.alarm_action("START"))


if __name__ == "__main__":
    unittest.main()
