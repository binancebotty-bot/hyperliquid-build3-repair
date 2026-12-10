"""Red-first tests for the CSV tail parser, send-attempt cache and append boundary check (branch fix/pacing-owed-20261210).

Run in isolation (from _archive/hl_stage2):
  env -i PATH=$PATH HL_LIVE_CONFIG_FILE=<temp json> HL_LIVE_ENV_FILE=/nonexistent python -u test_pacing_tail_parser_20261210.py
"""
from __future__ import annotations

import csv
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.setdefault("HL_LIVE_WS_ENABLED", "0")

import HL_Live_Copy_Service_Core as c  # noqa: E402

MARKER = "\x1eAUDIT_RECOVERY_BOUNDARY\x1e"
FIELDS = ["attempt_id", "coin", "notes", "status"]


def _fresh_cache():
    return {"path": None, "ino": None, "size": 0, "mtime": None, "tail": b"", "rows": None, "fields": None,
            "by_oid": None, "recovery": None}


class TailParserTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pacing_tail_")
        self.path = Path(self.tmp.name) / "send_attempts.csv"
        self._old_path = c.SEND_ATTEMPTS_CSV
        c.SEND_ATTEMPTS_CSV = self.path
        c._SEND_ROWS_CACHE = _fresh_cache()

    def tearDown(self):
        c.SEND_ATTEMPTS_CSV = self._old_path
        self.tmp.cleanup()

    def write_rows(self, rows):
        """Writes rows through the real writer; returns the byte offset at which each row starts."""
        starts = []
        for row in rows:
            starts.append(self.path.stat().st_size if self.path.exists() else 0)
            c.append_csv(self.path, FIELDS, row)
        return starts

    @staticmethod
    def proj(rows):
        return [{k: r.get(k, "") for k in FIELDS} for r in rows]

    def rows_fixture(self):
        return [
            {"attempt_id": "a1", "coin": "BTC", "notes": "plain", "status": "ORDER_FILLED"},
            {"attempt_id": "a2", "coin": "ETH", "notes": "first\nsecond,3,4", "status": "ORDER_RESTING"},
            {"attempt_id": "a3", "coin": "SOL", "notes": "x", "status": "ORDER_FILLED"},
            {"attempt_id": "a4", "coin": "NEAR", "notes": "p\nq\nr", "status": "ORDER_FILLED"},
            {"attempt_id": "a5", "coin": "ZEC", "notes": "end", "status": "ORDER_FILLED"},
        ]

    def test_every_window_is_a_suffix_of_the_full_rows(self):
        self.write_rows(self.rows_fixture())
        full = self.proj(c.read_csv_rows(self.path))
        size = self.path.stat().st_size
        for max_bytes in range(1, size):
            tail = self.proj(c.read_csv_tail_rows(self.path, max_bytes))
            self.assertEqual(full[len(full) - len(tail):], tail, f"window {max_bytes} bytes is not a suffix")

    def test_window_starting_exactly_on_a_row_keeps_that_row(self):
        starts = self.write_rows(self.rows_fixture())
        full = self.proj(c.read_csv_rows(self.path))
        size = self.path.stat().st_size
        for k, start in enumerate(starts):
            tail = self.proj(c.read_csv_tail_rows(self.path, size - start))
            self.assertEqual(tail, full[k:], f"window starting at row {k} dropped or mangled rows")

    def test_window_starting_inside_quoted_multiline_field_has_no_garbage_rows(self):
        self.write_rows(self.rows_fixture())
        raw = self.path.read_bytes()
        inner = raw.index(b"first\n") + len(b"first\n")  # physical LF inside the quoted notes of a2
        window = size = len(raw) - inner
        tail = self.proj(c.read_csv_tail_rows(self.path, window))
        full = self.proj(c.read_csv_rows(self.path))
        self.assertEqual(tail, full[2:], "torn row a2 must be dropped and a3..a5 kept")


class CacheParityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pacing_cache_")
        self.path = Path(self.tmp.name) / "send_attempts.csv"
        self._old_path = c.SEND_ATTEMPTS_CSV
        c.SEND_ATTEMPTS_CSV = self.path
        c._SEND_ROWS_CACHE = _fresh_cache()

    def tearDown(self):
        c.SEND_ATTEMPTS_CSV = self._old_path
        self.tmp.cleanup()

    KEYS = ["attempt_id", "coin", "status"]  # the send-attempt cache slims rows to the fields its readers use

    def cache_proj(self):
        return [{k: r.get(k, "") for k in self.KEYS} for r in c.send_attempt_rows()]

    def reader_proj(self):
        return [{k: r.get(k, "") for k in self.KEYS} for r in c.read_csv_rows(self.path)]

    def test_cache_does_not_skip_bytes_of_a_record_still_being_written(self):
        c.append_csv(self.path, FIELDS, {"attempt_id": "a1", "coin": "BTC", "notes": "n", "status": "ORDER_FILLED"})
        with self.path.open("ab") as fh:  # a concurrent reader sees a record mid-write, inside a quoted field
            fh.write(b'a2,ETH,"first\nsec')
        self.cache_proj()
        with self.path.open("ab") as fh:  # the write completes
            fh.write(b'ond,3,4",ORDER_RESTING\r\n')
        self.assertEqual(self.cache_proj(), self.reader_proj())
        self.assertEqual([r["attempt_id"] for r in self.cache_proj()], ["a1", "a2"])

    def test_literal_recovery_marker_inside_complete_quoted_value_is_data(self):
        c.append_csv(self.path, FIELDS, {"attempt_id": "a1", "coin": "BTC", "notes": "n", "status": "ORDER_FILLED"})
        c.append_csv(self.path, FIELDS, {"attempt_id": "a2", "coin": "ETH", "notes": "x" + MARKER + "y",
                                         "status": "ORDER_FILLED"})
        c.append_csv(self.path, FIELDS, {"attempt_id": "a3", "coin": "SOL", "notes": "z", "status": "ORDER_FILLED"})
        self.assertEqual(self.reader_proj(), self.cache_proj())
        self.assertEqual([r["attempt_id"] for r in self.cache_proj()], ["a1", "a2", "a3"])

    def test_torn_record_then_recovery_boundary_keeps_later_rows_in_parity(self):
        c.append_csv(self.path, FIELDS, {"attempt_id": "a1", "coin": "BTC", "notes": "n", "status": "ORDER_FILLED"})
        with self.path.open("ab") as fh:  # crash mid-record: no terminator
            fh.write(b'a2,ETH,"first')
        c.append_csv(self.path, FIELDS, {"attempt_id": "a3", "coin": "SOL", "notes": "z", "status": "ORDER_FILLED"})
        self.assertEqual(self.cache_proj(), self.reader_proj())
        self.assertEqual([r["attempt_id"] for r in self.cache_proj()], ["a1", "a3"])


class AppendBoundaryTests(unittest.TestCase):
    def test_second_append_does_not_reread_the_csv(self):
        """The first append in a process learns whether the file ends inside a quote (one read); later appends use the
        state append_csv keeps and never re-read the file."""
        tmp = tempfile.TemporaryDirectory(prefix="pacing_append_")
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "send_attempts.csv"
        big = ("big,BTC,\"" + "y" * 200 + "\",ORDER_FILLED\r\n") * 5000
        path.write_bytes(("attempt_id,coin,notes,status\r\n" + big + "torn,ETH").encode("utf-8"))
        c.append_csv(path, FIELDS, {"attempt_id": "n0", "coin": "SOL", "notes": "", "status": "ORDER_FILLED"})
        real_read_bytes = Path.read_bytes

        def guarded(self_path, *a, **k):
            if self_path == path:
                raise AssertionError("append re-read the whole CSV")
            return real_read_bytes(self_path, *a, **k)

        with mock.patch.object(Path, "read_bytes", guarded):
            c.append_csv(path, FIELDS, {"attempt_id": "n1", "coin": "SOL", "notes": "", "status": "ORDER_FILLED"})
        rows = list(csv.DictReader(io.StringIO(path.read_bytes().decode("utf-8-sig"), newline="")))
        self.assertEqual(rows[-1]["attempt_id"], "n1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
