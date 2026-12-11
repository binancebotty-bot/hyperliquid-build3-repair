from __future__ import annotations

import csv
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.setdefault("HL_LIVE_CONFIG_FILE", r"C:\Users\wigmore\lanes\_tmp\cfg\pacing6.json")
os.environ.setdefault("HL_LIVE_ENV_FILE", r"C:\nonexistent\pacing6-env")
os.environ.setdefault("HL_LIVE_WS_ENABLED", "0")

import HL_Live_Copy_Service_Core as c  # noqa: E402


class CsvReaderParityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dash_return_")
        self.path = Path(self.tmp.name) / "send_attempts.csv"
        self.fields = ["attempt_id", "leader_wallet", "coin", "side", "reduce_only_sent", "status"]
        header = io.StringIO()
        csv.writer(header).writerow(self.fields)
        self.path.write_bytes(header.getvalue().encode("utf-8") + b'"unfinished')
        c.SEND_ATTEMPTS_CSV = self.path
        c._SEND_ROWS_CACHE = {
            "path": None, "ino": None, "size": 0, "mtime": None, "tail": b"",
            "rows": None, "fields": None, "by_oid": None, "recovery": None,
        }

    def tearDown(self):
        self.tmp.cleanup()

    def append_valid_row(self):
        c.append_csv(self.path, self.fields, {
            "attempt_id": "owned-close-1", "leader_wallet": "leader-a", "coin": "BTC",
            "side": "SELL", "reduce_only_sent": "1", "status": "ORDER_FILLED",
        })

    def test_identical_bytes_have_same_cold_and_warm_cache_result(self):
        self.assertEqual(c.send_attempt_rows(), [])
        self.append_valid_row()
        warm = c.send_attempt_rows()
        final_bytes = self.path.read_bytes()

        c._SEND_ROWS_CACHE = {
            "path": None, "ino": None, "size": 0, "mtime": None, "tail": b"",
            "rows": None, "fields": None, "by_oid": None, "recovery": None,
        }
        cold = c.send_attempt_rows()
        self.assertEqual(self.path.read_bytes(), final_bytes)
        self.assertEqual(warm, cold)

    def test_append_tail_and_cache_agree_after_recovery_boundary(self):
        self.append_valid_row()
        full = c.read_csv_rows(self.path)
        tail = c.read_csv_tail_rows(self.path, 0)
        bounded_tail = c.read_csv_tail_rows(self.path, 80)
        cache = c.send_attempt_rows()
        expected = [{
            "attempt_id": "owned-close-1", "leader_wallet": "leader-a", "coin": "BTC",
            "side": "SELL", "reduce_only_sent": "1", "status": "ORDER_FILLED",
        }]
        project = lambda rows: [{key: row.get(key, "") for key in expected[0]} for row in rows]
        self.assertEqual(project(full), expected)
        self.assertEqual(project(tail), expected)
        self.assertEqual(project(bounded_tail), expected)
        self.assertEqual(project(cache), expected)


if __name__ == "__main__":
    unittest.main(verbosity=2)
