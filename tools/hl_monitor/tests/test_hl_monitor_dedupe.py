"""Red-fault alerts: each new fault is sent once, not again while it stays red, sent again after it clears,
and a failed send is retried on the next cycle."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import hl_monitor  # noqa: E402


class RedDedupeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hlmon_dedupe_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self._orig_state = hl_monitor.STATE_PATH
        hl_monitor.STATE_PATH = self.tmp / "state.json"  # never touch the live state file
        self.addCleanup(setattr, hl_monitor, "STATE_PATH", self._orig_state)
        self.scripted = {}
        self._orig_collect = hl_monitor.collect_red_faults
        hl_monitor.collect_red_faults = lambda config, state=None: dict(self.scripted)
        self.addCleanup(setattr, hl_monitor, "collect_red_faults", self._orig_collect)
        self.sent = []
        self.push_result = True
        self._orig_push = hl_monitor.telegram_push_text
        hl_monitor.telegram_push_text = self._fake_push
        self.addCleanup(setattr, hl_monitor, "telegram_push_text", self._orig_push)

    def _fake_push(self, config, message):
        self.sent.append(message)
        return self.push_result

    def cycle(self, state):
        return hl_monitor.process_red_faults({}, state)

    def test_new_fault_is_sent_once_while_it_stays_red(self):
        state = {}
        self.scripted = {"missed:m1": "HL RED: missed leader trade"}
        self.cycle(state)
        self.cycle(state)
        self.cycle(state)
        self.assertEqual(self.sent, ["HL RED: missed leader trade"])
        self.assertEqual(state["red_sent"], ["missed:m1"])

    def test_fault_that_clears_is_sent_again_when_it_returns(self):
        state = {}
        self.scripted = {"missed:m1": "HL RED: missed leader trade"}
        self.cycle(state)
        self.scripted = {}
        self.cycle(state)
        self.assertEqual(state["red_sent"], [])
        self.scripted = {"missed:m1": "HL RED: missed leader trade"}
        self.cycle(state)
        self.assertEqual(len(self.sent), 2)

    def test_failed_send_is_retried_next_cycle(self):
        state = {}
        self.scripted = {"integrity:r1": "HL RED: integrity fault"}
        self.push_result = None  # Telegram not configured or the send failed
        self.cycle(state)
        self.assertEqual(state.get("red_sent", []), [])
        self.push_result = True
        self.cycle(state)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(state["red_sent"], ["integrity:r1"])


if __name__ == "__main__":
    unittest.main()
