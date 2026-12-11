"""Red-first: Boss 12-08 tolerance ruling, OPEN side.
An entry/add outside tolerance rests a limit at the leader's price AND writes a Reconciliation alert.
Within/better opens are sent at once and write no tolerance alert."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_close_tolerance_20261208 as tol
import HL_Live_Copy_Service_Core as c


def _rows_for(gw):
    rows = []
    gw.audit.append_reconciliation = lambda event, status, **kw: rows.append((event, status, kw))
    return rows


def _rest_result(gw, rows, mid_px):
    # mirrors the real rest call site: missed-entry decision says "not take" (moved beyond tolerance)
    missed = c.missed_entry_decision("BUY", 100.0, mid_px, mid_px, 100.0)
    assert missed["ok"] and not missed["take"]
    intent = tol.intent()
    intent = c.Intent("i-open", c.LeaderFill("f-open", tol.LEADER, "BTC", "BUY", 100.0, 1.0,
                      c.utc_now_ms(), "TEST"), "BUY", 1.0, 100.0, "LIVE", "fixed",
                      "ENTRY_ALLOWED", "ENTRY", "s-open", "", "LONG", 1.0, 1.0,
                      True, True, c.utc_now_ms(), "lifecycle=ENTRY;")
    resp = {"status": "ok", "response": {"data": {"statuses": [{"resting": {"oid": "2002"}}]}}}
    return gw._resting_entry_result(intent, "BTC", resp, 100.0, 1.0, {}, missed,
                                    "price moved beyond tolerance before the copy")


def test_open_outside_tolerance_writes_reconciliation_alert():
    gw = tol.gateway(tolerance_pct=0.5, held=0.0, entry=100.0)
    rows = _rows_for(gw)
    ok, status, res = _rest_result(gw, rows, 110.0)
    assert res["limit_px"] == 100.0, res
    alerts = [r for r in rows if "MISSED" in r[0] or "TOLERANCE" in r[0]]
    assert alerts, rows


def test_open_within_tolerance_writes_no_tolerance_alert():
    gw = tol.gateway(tolerance_pct=0.5, held=0.0, entry=100.0)
    rows = _rows_for(gw)
    missed = c.missed_entry_decision("BUY", 100.0, 100.2, 100.2, 50.0)
    assert missed["take"]
    alerts = [r for r in rows if "TOLERANCE" in r[0]]
    assert not alerts
