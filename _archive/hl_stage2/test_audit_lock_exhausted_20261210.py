"""A1 (coordinator item, 10 Dec): when the audit-lock wait is exhausted on a CLOSE's pre-send write, the close must
fail loud and leave durable evidence: no exchange call, a reconciliation row that names the retry/held state, and the
pre-send audit path kept (not silently skipped). Reuses the tolerance test harness (same env, same stubs).
Run: python -m pytest -q test_audit_lock_exhausted_20261210.py   (from _archive/hl_stage2)"""
import importlib.util
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
import sys as _iso_sys, os as _iso_os
_iso_sys.path.insert(0, _iso_os.path.dirname(_iso_os.path.abspath(__file__)))
import _test_isolation  # noqa: F401  (test data and network isolation)
_spec = importlib.util.spec_from_file_location("tol_harness", HERE / "test_close_tolerance_20261208.py")
tol = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tol)
c = tol.c


def _run_close_with_exhausted_pending_write(monkeypatch):
    """Real lock path: the append to send_attempts.csv times out in append_csv (its own file lock); the reconciliation
    file has its own lock and stays writable, as in production."""
    tol.FOLLOWER_MID = 100.0
    monkeypatch.setattr(c, "follower_mid", lambda coin: 100.0)
    tol.CALLS.clear()
    real_append = c.append_csv

    def lock_exhausted_on_send_attempts(path, fieldnames, row):
        if Path(path).name == Path(c.SEND_ATTEMPTS_CSV).name:
            raise TimeoutError(f"audit append lock timed out for {Path(path).name} after 2.000s")
        return real_append(path, fieldnames, row)

    monkeypatch.setattr(c, "append_csv", lock_exhausted_on_send_attempts)
    gw = tol.gateway(tolerance_pct=1.0, held=1.0, entry=100.0)
    intent = tol.intent()
    result = gw.send_if_allowed(intent)
    return gw, intent, result


def test_exhausted_lock_close_is_not_sent_and_fails_loud(monkeypatch):
    gw, intent, (ok, status, *_rest) = _run_close_with_exhausted_pending_write(monkeypatch)
    assert tol.CALLS == [], "a close was sent with no pre-send audit row"
    assert ok is False
    assert status == "SEND_NOT_ATTEMPTED_AUDIT_WRITE_FAILED", status


def test_exhausted_lock_close_leaves_durable_reconciliation_evidence(monkeypatch):
    before = len(c.read_csv_rows(c.RECONCILIATION_CSV))
    gw, intent, _ = _run_close_with_exhausted_pending_write(monkeypatch)
    rows = c.read_csv_rows(c.RECONCILIATION_CSV)[before:]
    mine = [r for r in rows if r.get("intent_id") == intent.intent_id]
    assert mine, "no durable reconciliation row for the close that could not be audited"
    assert any("AUDIT_WRITE_FAILED" in (r.get("status") or "") or "AUDIT_WRITE_FAILED" in (r.get("terminal_state") or "")
               for r in mine), mine
