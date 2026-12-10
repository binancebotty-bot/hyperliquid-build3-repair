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

    def test_released_unaccepted_roster_rows_do_not_count(self):
        ts_ms = int(self.now * 1000)
        write_rows(self.path, [{"ts": ts_ms, "k": "released_unaccepted", "id": "x", "w": "0xf5d81a13", "c": "BTC"}])
        self.assertFalse(hl_monitor.leader_fills_arriving(self.path, ROSTER, self.now))

    def test_poll_dispatched_roster_rows_count_as_real_fills(self):
        ts_ms = int(self.now * 1000)
        write_rows(self.path, [{"ts": ts_ms, "k": "poll_dispatched", "id": "x", "w": "0xf5d81a13", "c": "BTC", "t": ts_ms}])
        self.assertTrue(hl_monitor.leader_fills_arriving(self.path, ROSTER, self.now))

    def test_reoffered_old_fill_does_not_count_even_if_row_is_new(self):
        # poll_dispatched rows are written when an old fill is re-offered: the row is new, the fill (t) is old.
        ts_ms = int(self.now * 1000)
        old_fill_ms = ts_ms - 400 * 60 * 1000
        write_rows(self.path, [{"ts": ts_ms, "k": "poll_dispatched", "id": "x", "w": "0xf5d81a13", "c": "BTC", "t": old_fill_ms}])
        self.assertFalse(hl_monitor.leader_fills_arriving(self.path, ROSTER, self.now))

    def test_non_roster_fill_rows_do_not_count(self):
        write_rows(self.path, [{"ts": 1, "k": "fill", "id": "x", "w": "0x06ee56c1", "c": "BTC"}])
        self.assertFalse(hl_monitor.leader_fills_arriving(self.path, ROSTER, self.now))

    def test_recent_roster_fill_counts(self):
        ts_ms = int(self.now * 1000)
        write_rows(self.path, [{"ts": ts_ms, "k": "poll_dispatched", "id": "x", "w": "0xf5d81a13", "c": "BTC", "t": ts_ms}])
        self.assertTrue(hl_monitor.leader_fills_arriving(self.path, ROSTER, self.now))

    def test_missing_file_is_not_arriving(self):
        self.assertFalse(hl_monitor.leader_fills_arriving(self.tmp / "absent.jsonl", ROSTER, self.now))


class RosterSourceTest(unittest.TestCase):
    def test_roster_comes_from_engine_live_config_not_monitor_copy(self):
        tmp = Path(tempfile.mkdtemp())
        live = {"wallets": {"0xdbcbf37557ec7cf8273faef29bc0866bcfe9d6c1": {}, "0x06ee56c1682ee8a6b504a0ebef23ec27766449e0": {}}}
        (tmp / "live_config.json").write_text(json.dumps(live), encoding="utf-8")
        stale_monitor_list = ["0x010461c14e146ac35fe42271bdc1134ee31c703a"]
        roster = hl_monitor.roster_from_live_config(tmp, stale_monitor_list)
        self.assertEqual(sorted(roster), sorted(live["wallets"].keys()))

    def test_roster_falls_back_to_monitor_list_when_live_config_missing(self):
        tmp = Path(tempfile.mkdtemp())
        fallback = ["0x010461c14e146ac35fe42271bdc1134ee31c703a"]
        self.assertEqual(hl_monitor.roster_from_live_config(tmp, fallback), fallback)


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

