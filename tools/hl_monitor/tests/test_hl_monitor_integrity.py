"""Red-first tests: the monitor must read the integrity keys the engine actually writes, and must
log a clear error when Telegram settings are missing."""
import copy
import json
import logging
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import hl_monitor  # noqa: E402

FIXTURE = HERE / "fixtures" / "live_integrity_status.json"


def load_fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


class IntegrityKeysTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hlmon_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.config = {"audit_dir": str(self.tmp)}

    def write_status(self, obj):
        (self.tmp / "live_integrity_status.json").write_text(json.dumps(obj), encoding="utf-8")

    def faults(self):
        return hl_monitor.collect_red_faults(self.config, state={})

    def test_live_sample_has_no_integrity_unavailable_fault(self):
        # RED before the fix: the monitor looks for hard_copy_invariant["rows"], which the engine no longer writes.
        self.write_status(load_fixture())
        self.assertNotIn("input:integrity", self.faults())

    def test_active_red_row_raises_integrity_fault(self):
        status = load_fixture()
        status["hard_copy_invariant"]["active_red_rows"] = [{"row_id": "r1"}]
        self.write_status(status)
        self.assertIn("integrity:r1", self.faults())

    def test_missed_terminal_row_raises_red(self):
        # A leader trade the engine recorded as missed must turn the monitor red.
        status = load_fixture()
        status["hard_copy_invariant"]["missed_terminal_rows"] = [{"row_id": "m1", "coin": "#648561"}]
        self.write_status(status)
        keys = self.faults()
        self.assertTrue(any(k.startswith("missed:") for k in keys), keys)

    def test_missing_file_is_still_unavailable(self):
        self.assertIn("input:integrity", self.faults())


class TelegramSettingsTest(unittest.TestCase):
    def test_missing_telegram_settings_logs_one_clear_error(self):
        config = {"push_env": {"bot_token": "HL_TEST_UNSET_TOKEN", "chat_id": "HL_TEST_UNSET_CHAT"}}
        os.environ.pop("HL_TEST_UNSET_TOKEN", None)
        os.environ.pop("HL_TEST_UNSET_CHAT", None)
        hl_monitor._TELEGRAM_UNSET_LOGGED = False
        with self.assertLogs("trading_stack.hl_monitor", level=logging.ERROR) as cm:
            first = hl_monitor.telegram_push_text(config, "x")
            second = hl_monitor.telegram_push_text(config, "y")
        self.assertIsNone(first)
        self.assertIsNone(second)
        self.assertEqual(len(cm.records), 1, cm.output)
        self.assertIn("TELEGRAM", cm.output[0])


if __name__ == "__main__":
    unittest.main()
