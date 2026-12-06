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
    def test_engine_command_line_must_carry_every_flag(self):
        self.assertTrue(g.is_engine_cmdline(LIVE))
        self.assertFalse(g.is_engine_cmdline('pythonw.exe HL_Live_Copy_Service_Core.py --loop --ws'))

    def test_guard_and_unrelated_processes_are_not_engines(self):
        rows = [(1, LIVE), (2, "python.exe hl_guard.py HL_Live_Copy_Service_Core.py --loop --ws --poll-live --poll-copy --reconcile-exchange"),
                (3, "python.exe -m uvicorn HL_Copy_App_SSOT:app")]
        self.assertEqual(g.engine_pids(rows), [1])


if __name__ == "__main__":
    unittest.main()
