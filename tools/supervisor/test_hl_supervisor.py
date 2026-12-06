"""Tests for the supervisor's pure decision logic and holder parsing. No processes are started."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hl_supervisor as hs  # noqa: E402


def svc(name="engine", last_start=0.0, restarts=None):
    return hs.Service(name, argv=["x"], cwd=".", pid_file="p", expect_in_cmdline="x",
                      restarts=list(restarts or []), last_start=last_start)


class Decide(unittest.TestCase):
    def test_running_service_is_left_alone(self):
        self.assertEqual(hs.decide(svc(), True, 1000.0, False).kind, "NONE")

    def test_dead_engine_restarts_when_no_other_lock_holder(self):
        self.assertEqual(hs.decide(svc(), False, 1000.0, False).kind, "START")

    def test_engine_never_starts_while_another_engine_holds_the_lock(self):
        act = hs.decide(svc(), False, 1000.0, True)
        self.assertEqual(act.kind, "SKIP_LOCK_HELD")

    def test_lock_holder_does_not_block_the_ui(self):
        self.assertEqual(hs.decide(svc("ui"), False, 1000.0, True).kind, "START")

    def test_backoff_between_restarts(self):
        self.assertEqual(hs.decide(svc(last_start=1000.0), False, 1005.0, False).kind, "SKIP_BACKOFF")
        self.assertEqual(hs.decide(svc(last_start=1000.0), False, 1000.0 + hs.RESTART_BACKOFF_S, False).kind, "START")

    def test_rate_limit_alarms_instead_of_restarting(self):
        now = 10000.0
        restarts = [now - 60 * i for i in range(1, hs.MAX_RESTARTS_PER_HOUR + 1)]
        act = hs.decide(svc(restarts=restarts), False, now, False)
        self.assertEqual(act.kind, "ALARM")

    def test_old_restarts_do_not_count_toward_the_limit(self):
        now = 10000.0
        restarts = [now - 7200 - i for i in range(hs.MAX_RESTARTS_PER_HOUR + 5)]
        self.assertEqual(hs.decide(svc(restarts=restarts), False, now, False).kind, "START")


class HolderParsing(unittest.TestCase):
    def test_live_holder_detected(self):
        with tempfile.TemporaryDirectory() as d:
            lock = Path(d) / "engine-global.lock"
            (Path(d) / "engine-global.lock.holder.json").write_text(json.dumps({"pid": __import__("os").getpid()}))
            self.assertTrue(hs.lock_holder_alive(lock))

    def test_missing_or_garbage_holder_is_not_alive(self):
        with tempfile.TemporaryDirectory() as d:
            lock = Path(d) / "engine-global.lock"
            self.assertFalse(hs.lock_holder_alive(lock))
            (Path(d) / "engine-global.lock.holder.json").write_text("not json")
            self.assertFalse(hs.lock_holder_alive(lock))


if __name__ == "__main__":
    unittest.main()
