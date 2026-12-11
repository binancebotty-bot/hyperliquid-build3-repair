import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sys as _iso_sys, os as _iso_os
_iso_sys.path.insert(0, _iso_os.path.dirname(_iso_os.path.abspath(__file__)))
import _test_isolation  # noqa: F401  (test data and network isolation)
import HL_Live_Copy_Service_Core as core


RECOVERY_MARKER = b"\x1eAUDIT_RECOVERY_BOUNDARY\x1e"


def check_iter_csv_rows_recovers_after_torn_quoted_multiline_row(path):
    expected = [("base", "ok"), ("next", "safe")]
    assert [(row["id"], row["value"]) for row in core.iter_csv_rows(path)] == expected
    assert [(row["id"], row["value"]) for row in core.read_csv_rows(path)] == expected


def check_read_csv_rows_keeps_recovery_marker_inside_quoted_multiline_value(path):
    expected = [("1", f"before\n{RECOVERY_MARKER.decode()}\nafter"), ("2", "ok")]
    assert [(row["id"], row["value"]) for row in core.read_csv_rows(path)] == expected
    assert [(row["id"], row["value"]) for row in core.iter_csv_rows(path)] == expected


def test_torn_quoted_multiline_row_recovers(tmp_path):
    path = tmp_path / "torn.csv"
    path.write_bytes(b"id,value\nbase,ok\npartial,\"first line\nsecond line\n" + RECOVERY_MARKER + b"\nnext,safe\n")
    check_iter_csv_rows_recovers_after_torn_quoted_multiline_row(path)


def test_recovery_marker_inside_quoted_value_is_kept(tmp_path):
    path = tmp_path / "marker-data.csv"
    path.write_bytes(b'id,value\n1,"before\n' + RECOVERY_MARKER + b'\nafter"\n2,ok\n')
    check_read_csv_rows_keeps_recovery_marker_inside_quoted_multiline_value(path)


def run_case(name, test, filename, contents):
    with tempfile.TemporaryDirectory(prefix="csv_reader_parity_") as directory:
        path = Path(directory) / filename
        path.write_bytes(contents)
        try:
            test(path)
        except Exception as exc:
            print(f"FAIL::{name} | {type(exc).__name__}: {exc}")
            return False
        print(f"PASS::{name}")
        return True


if __name__ == "__main__":
    cases = [
        ("TORN_QUOTED_MULTILINE_RECOVERY", check_iter_csv_rows_recovers_after_torn_quoted_multiline_row,
         "torn.csv", b"id,value\nbase,ok\npartial,\"first line\nsecond line\n" + RECOVERY_MARKER + b"\nnext,safe\n"),
        ("AMBIGUOUS_MARKER_IN_QUOTED_MULTILINE", check_read_csv_rows_keeps_recovery_marker_inside_quoted_multiline_value,
         "marker-data.csv", b'id,value\n1,"before\n' + RECOVERY_MARKER + b'\nafter"\n2,ok\n'),
    ]
    passed = sum(run_case(*case) for case in cases)
    failed = len(cases) - passed
    print(f"RESULT::csv_reader_parity | PASS={passed} FAIL={failed}")
    raise SystemExit(1 if failed else 0)
