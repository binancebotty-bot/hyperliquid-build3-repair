"""Audit outage dedupe (coordinator ruling, 10 Dec): one reconciliation row (one alert) per audit outage, not one per
refused retry. An outage ends when a pending-send row is written again. Red first: 3 refusals wrote 3 rows.
Run: python -m pytest -q -p no:cacheprovider test_audit_outage_one_row_20261210.py   (from _archive/hl_stage2)"""
import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
import sys as _iso_sys, os as _iso_os
_iso_sys.path.insert(0, _iso_os.path.dirname(_iso_os.path.abspath(__file__)))
import _test_isolation  # noqa: F401  (test data and network isolation)
_spec = importlib.util.spec_from_file_location("tol_harness_outage", HERE / "test_close_tolerance_20261208.py")
tol = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tol)
c = tol.c


def _audit_rows_terminal(before):
    rows = c.read_csv_rows(c.RECONCILIATION_CSV)[before:]
    return [r for r in rows if (r.get("terminal_state") or "") == "AUDIT_WRITE_FAILED"]


def _exhaust_send_attempts(monkeypatch):
    real = c.append_csv

    def exhausted(path, fieldnames, row):
        if Path(path).name == Path(c.SEND_ATTEMPTS_CSV).name:
            raise TimeoutError("audit append lock timed out")
        return real(path, fieldnames, row)

    monkeypatch.setattr(c, "append_csv", exhausted)


def test_one_row_per_outage_not_per_refused_retry(monkeypatch):
    tol.FOLLOWER_MID = 100.0
    monkeypatch.setattr(c, "follower_mid", lambda coin: 100.0)
    tol.CALLS.clear()
    gw = tol.gateway(tolerance_pct=1.0, held=1.0, entry=100.0)
    before = len(c.read_csv_rows(c.RECONCILIATION_CSV))
    _exhaust_send_attempts(monkeypatch)
    for _ in range(3):  # three refused retries of the same close during one outage
        assert gw.send_if_allowed(tol.intent())[1] == "SEND_NOT_ATTEMPTED_AUDIT_WRITE_FAILED"
    assert tol.CALLS == []
    assert len(_audit_rows_terminal(before)) == 1, "one audit outage wrote one row per refused retry"


def test_a_cleared_outage_gets_its_own_row(monkeypatch):
    tol.FOLLOWER_MID = 100.0
    monkeypatch.setattr(c, "follower_mid", lambda coin: 100.0)
    tol.CALLS.clear()
    gw = tol.gateway(tolerance_pct=1.0, held=1.0, entry=100.0)
    before = len(c.read_csv_rows(c.RECONCILIATION_CSV))
    _exhaust_send_attempts(monkeypatch)
    gw.send_if_allowed(tol.intent())
    monkeypatch.undo()  # the audit file is writable again: the next pending-send row clears the outage
    monkeypatch.setattr(c, "follower_mid", lambda coin: 100.0)
    gw.send_if_allowed(tol.intent())
    assert gw.__dict__.get("_audit_outage_open") is False
    _exhaust_send_attempts(monkeypatch)
    # the same writer the send path uses for a refused pre-send audit, after the outage cleared
    second = tol.intent()
    second.intent_id = "i-tol-second-outage"
    gw._append_local_block_reconciliation(second, "SEND_NOT_ATTEMPTED_AUDIT_WRITE_FAILED",
                                          {"terminal_state": "AUDIT_WRITE_FAILED", "operator_action": "CHECK_DISK_AND_AUDIT_FILES"})
    assert len(_audit_rows_terminal(before)) == 2
