"""A1 requeue (Boss/coordinator ruling, 10 Dec): a close that stops at SEND_NOT_ATTEMPTED_AUDIT_WRITE_FAILED is never
dropped. It is held on the existing held-entry path (durable, restart-safe), re-offered on a later round through the
normal close gates, sent at most once, capped at the sleeve, and its audit row stays.
Red first: every test fails on the current core (no hold for a failed close; the held loop drops a refused close).
Run: python -m pytest -q -p no:cacheprovider test_close_audit_requeue_20261210.py   (from _archive/hl_stage2)"""
import csv
import importlib.util
import os
import threading
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
import sys as _iso_sys, os as _iso_os
_iso_sys.path.insert(0, _iso_os.path.dirname(_iso_os.path.abspath(__file__)))
import _test_isolation  # noqa: F401  (test data and network isolation)
_spec = importlib.util.spec_from_file_location("tol_harness_rq", HERE / "test_close_tolerance_20261208.py")
tol = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tol)
c = tol.c
M = c.LiveCopyCore
AUDIT_HOLD = "SEND_NOT_ATTEMPTED_AUDIT_WRITE_FAILED"


def close_intent(intent_id="close-rq-1", size=1.0):
    fill = c.LeaderFill("rq-fill", tol.LEADER, "BTC", "SELL", 100.0, size, c.utc_now_ms(), "TEST")
    return c.Intent(intent_id, fill, "SELL", size, size * 100.0, "LIVE", "fixed", "EXIT_ALLOWED", "EXIT", "s-rq", "",
                    "LONG", size, size, True, True, c.utc_now_ms(), "lifecycle=EXIT;")


def holder(tmp_path, outcomes):
    """Core methods bound to a stub. outcomes: queue of (sent, status) the sender returns per offer."""
    offers, terminals, rows = [], [], []
    send_hist = tmp_path / "send_attempts_stub.csv"
    send_hist.write_text("intent_id\n", encoding="utf-8")

    def send_if_allowed(intent, reason):
        offers.append(intent)
        sent, status = outcomes.pop(0)
        if sent:  # a real send leaves its durable send row, which the held loop reads as "already sent"
            with open(send_hist, "a", encoding="utf-8", newline="") as fh:
                csv.writer(fh).writerow([intent.intent_id])
        return sent, status

    h = SimpleNamespace(
        _held_path=tmp_path / "held.json", _deferred_lock=threading.Lock(), _deferred_thread=None,
        _send_attempts_path=send_hist, cfg=SimpleNamespace(wallet_admission=lambda w: None),
        audit=SimpleNamespace(append_reconciliation=lambda *a, **k: rows.append((a, k))),
        sender=SimpleNamespace(send_if_allowed=send_if_allowed),
        _append_send_terminal=lambda *a, **k: terminals.append(a),
        _start_held_entry_thread=lambda: None, _FLIP_OPEN_NOTE=M._FLIP_OPEN_NOTE,
        _CLOSE_AUDIT_HOLD=AUDIT_HOLD,
    )
    for name in ("_hold_built_entry", "_hold_failed_close", "_persist_held_entries", "_retry_held_entries"):
        setattr(h, name, types.MethodType(getattr(M, name), h))
    return h, offers, terminals


def test_failed_close_is_held_not_dropped(tmp_path, monkeypatch):
    h, offers, terminals = holder(tmp_path, [])
    intent = close_intent()
    fill = intent.fill
    assert h._hold_failed_close(fill, intent, AUDIT_HOLD) is True, "a close the audit could not record was not held"
    assert intent.intent_id in h._held_entries


def test_other_refusals_are_not_held_by_this_path(tmp_path):
    h, _offers, _terminals = holder(tmp_path, [])
    intent = close_intent()
    assert h._hold_failed_close(intent.fill, intent, "SEND_NOT_ATTEMPTED_SPOT_MARKET_SKIPPED") is False


def test_refused_close_stays_held_while_audit_keeps_failing(tmp_path, monkeypatch):
    monkeypatch.setenv("HL_LIVE_CLOSE_RETRY_INTERVAL_MS", "0")
    h, offers, terminals = holder(tmp_path, [(False, AUDIT_HOLD), (False, AUDIT_HOLD)])
    intent = close_intent()
    h._hold_failed_close(intent.fill, intent, AUDIT_HOLD)
    h._retry_held_entries()
    assert intent.intent_id in h._held_entries, "a close refused by the audit was dropped from the held path"
    assert terminals == [], "a refused close was terminal-dropped"


def test_retry_next_cycle_sends_once_and_clears(tmp_path, monkeypatch):
    monkeypatch.setenv("HL_LIVE_CLOSE_RETRY_INTERVAL_MS", "0")
    h, offers, terminals = holder(tmp_path, [(False, AUDIT_HOLD), (True, "SENT")])
    intent = close_intent()
    h._hold_failed_close(intent.fill, intent, AUDIT_HOLD)
    h._retry_held_entries()      # round 1: audit still failing, stays held
    h._retry_held_entries()      # round 2: sent once
    h._retry_held_entries()      # round 3: already sent, never sent again
    assert len(offers) == 2, f"close offered {len(offers)} times, expected 1 retry after the refusal"
    assert intent.intent_id not in h._held_entries
    assert terminals == []


def test_restart_keeps_the_held_close(tmp_path):
    h, _offers, _terminals = holder(tmp_path, [])
    intent = close_intent()
    h._hold_failed_close(intent.fill, intent, AUDIT_HOLD)
    assert (tmp_path / "held.json").exists(), "held close not on disk"


def test_retry_through_real_gateway_is_capped_at_sleeve(monkeypatch):
    """The retried close goes through the normal close gates: sent size never exceeds the leader's sleeve (0.5 here,
    intent asks for 1.0). Audit lock exhausted on the first attempt, released for the retry."""
    tol.FOLLOWER_MID = 100.0
    monkeypatch.setattr(c, "follower_mid", lambda coin: 100.0)
    tol.CALLS.clear()
    real_append = c.append_csv

    def exhausted(path, fieldnames, row):
        if Path(path).name == Path(c.SEND_ATTEMPTS_CSV).name:
            raise TimeoutError("audit append lock timed out")
        return real_append(path, fieldnames, row)

    monkeypatch.setattr(c, "append_csv", exhausted)
    gw = tol.gateway(tolerance_pct=1.0, held=0.5, entry=100.0)
    intent = close_intent(size=1.0)
    first = gw.send_if_allowed(intent)
    assert first[1] == AUDIT_HOLD and tol.CALLS == []
    monkeypatch.setattr(c, "append_csv", real_append)
    second = gw.send_if_allowed(intent)
    assert tol.CALLS, "retry did not reach the exchange"
    assert all(abs(call["size"]) <= 0.5 + 1e-9 for call in tol.CALLS), tol.CALLS


def test_fill_path_holds_before_dropping_the_close():
    """Wiring: the fill path must hold a failed close before it writes the terminal row that would drop it."""
    src = (HERE / "HL_Live_Copy_Service_Core.py").read_text(encoding="utf-8")
    at = src.index("sent, send_status = self.sender.send_if_allowed(intent, entry_block_reason)")
    hold = src.index("self._hold_failed_close(fill, intent, send_status)", at)
    drop = src.index("self._append_send_terminal(fill, intent, send_status)", at)
    assert at < hold < drop
