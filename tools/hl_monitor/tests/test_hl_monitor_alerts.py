"""Red-first tests: leader-fill freshness must read rows, not file mtime; Telegram failures must log HTTP status."""
import io
import json
import logging
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hl_monitor  # noqa: E402

ROSTER = ["0x010461c14e146ac35fe42271bdc1134ee31c703a", "0xf5d81a135f756ca16544e53c20fc20643ec3ad53"]


def write_rows(path, rows):
    with open(path, "w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")


class LeaderFillsArrivingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "fill_trace.jsonl"
        self.now = time.time()

    def test_heartbeat_only_rows_do_not_count_as_fills(self):
        write_rows(self.path, [
            {"ts": 1, "k": "proc_start", "id": "x", "w": "0x010461c1", "c": "BTC"},
            {"ts": 2, "k": "proc_end", "id": "y", "w": "0x010461c1", "c": "ETH"},
            {"ts": 3, "k": "poll_dispatched", "id": "z", "w": "0x010461c1", "c": "BTC"},
        ])
        self.assertFalse(hl_monitor.leader_fills_arriving(self.path, ROSTER, self.now))

    def test_non_roster_fill_rows_do_not_count(self):
        write_rows(self.path, [{"ts": 1, "k": "fill", "id": "x", "w": "0x06ee56c1", "c": "BTC"}])
        self.assertFalse(hl_monitor.leader_fills_arriving(self.path, ROSTER, self.now))

    def test_recent_roster_fill_counts(self):
        ts_ms = int(self.now * 1000)
        write_rows(self.path, [{"ts": ts_ms, "k": "fill", "id": "x", "w": "0xf5d81a13", "c": "BTC"}])
        self.assertTrue(hl_monitor.leader_fills_arriving(self.path, ROSTER, self.now))

    def test_missing_file_is_not_arriving(self):
        self.assertFalse(hl_monitor.leader_fills_arriving(self.tmp / "absent.jsonl", ROSTER, self.now))


class TelegramFailureLoggingTest(unittest.TestCase):
    def test_http_error_logs_status_and_description_without_token(self):
        config = {"push_env": {"bot_token": "T_ENV", "chat_id": "C_ENV"}}
        body = io.BytesIO(json.dumps({"ok": False, "error_code": 403,
                                      "description": "Forbidden: bot was blocked by the user"}).encode())
        err = urllib.error.HTTPError("https://api.telegram.org/botSECRET/sendMessage", 403, "Forbidden", {}, body)
        with mock.patch.dict("os.environ", {"T_ENV": "SECRETTOKEN", "C_ENV": "123"}), \
                mock.patch("hl_monitor.urllib.request.urlopen", side_effect=err), \
                self.assertLogs(hl_monitor.LOGGER, level=logging.WARNING) as logs:
            self.assertFalse(hl_monitor.telegram_push_text(config, "test"))
        text = "\n".join(logs.output)
        self.assertIn("403", text)
        self.assertIn("bot was blocked by the user", text)
        self.assertNotIn("SECRETTOKEN", text)
        self.assertNotIn("botSECRET", text)


if __name__ == "__main__":
    unittest.main()
