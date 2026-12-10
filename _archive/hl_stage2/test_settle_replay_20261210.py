"""Red-first tests for the settle/replay review items (integ d6fbd626, PR #8 comment 7575133832).

Each test is independent: run one with `pytest test_settle_replay_20261210.py::<name>` (own process each).
No network: the exchange boundary (_XNET, cancel, status) is faked; audit files are temp.
"""
from __future__ import annotations

import csv
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="settle_replay_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_CONFIG_FILE": str(TMP / "live-config.json"),
    "HL_LIVE_ENV_FILE": str(TMP / "missing.env"), "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
})
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as c  # noqa: E402


class FakeXnet:
    def __init__(self, responder):
        self.responder = responder

    def post_many(self, _fetcher, payloads, *_args):
        return self.responder(payloads)


def _status_by_ref(table):
    """table: cloid -> status dict. Returns a responder for orderStatus payloads."""
    def responder(payloads):
        out = []
        for p in payloads:
            out.append({"ok": True, "data": {"order": {"order": table[str(p["oid"])]}}})
        return out
    return responder


def _writer_row(intent_id, cloid, created_ms):
    return {"intent_id": intent_id, "created_at_ms": str(created_ms), "exchange_order_id": "",
            "cloid": cloid, "status": "ORDER_SENT", "terminal_state": "ORDER_SENT"}


def _gateway_with_ledger(name):
    root = TMP / name
    root.mkdir(parents=True, exist_ok=True)
    ledger = c.ManualLedger(root / "ledger.json")
    gw = object.__new__(c.SenderGateway)
    gw.ledger = ledger
    c.SEND_ATTEMPTS_CSV = root / "send_attempts.csv"
    return gw, ledger


def test_recovery_checks_every_attempt_not_only_latest():
    """Background settlement must use all attempts: the latest attempt is terminal but an earlier open order is
    still live, so the reservation must stay held."""
    gw, ledger = _gateway_with_ledger("every_attempt")
    ledger.reserve_close("wallet|BTC", "multi", 0.5, 1.0)
    ledger.settle_close("multi", hold=True)
    writer = object.__new__(c.AuditLogWriter)
    c.AuditLogWriter.append_send_attempt(writer, _writer_row("multi", "0x" + "1" * 32, 1))
    c.AuditLogWriter.append_send_attempt(writer, _writer_row("multi", "0x" + "2" * 32, 2))
    table = {
        "0x" + "1" * 32: {"status": "open", "origSz": "0.5", "sz": "0.5"},
        "0x" + "2" * 32: {"status": "canceled", "origSz": "0.5", "sz": "0.5"},
    }
    c._XNET = FakeXnet(_status_by_ref(table))
    result = gw.recover_held_close_reservations_full_history(limit=8)
    assert result["resolved"] == 0
    assert ledger._close_reserved()["multi"].get("hold") is True


def test_recovery_releases_only_when_every_attempt_is_terminal():
    gw, ledger = _gateway_with_ledger("all_terminal")
    ledger.reserve_close("wallet|BTC", "multi", 0.5, 1.0)
    ledger.settle_close("multi", hold=True)
    writer = object.__new__(c.AuditLogWriter)
    c.AuditLogWriter.append_send_attempt(writer, _writer_row("multi", "0x" + "1" * 32, 1))
    c.AuditLogWriter.append_send_attempt(writer, _writer_row("multi", "0x" + "2" * 32, 2))
    table = {
        "0x" + "1" * 32: {"status": "filled", "origSz": "0.5", "sz": "0.3"},
        "0x" + "2" * 32: {"status": "canceled", "origSz": "0.5", "sz": "0.5"},
    }
    c._XNET = FakeXnet(_status_by_ref(table))
    result = gw.recover_held_close_reservations_full_history(limit=8)
    assert result["resolved"] == 1
    row = ledger._close_reserved()["multi"]
    assert row.get("hold") is None and abs(row["size"] - 0.2) < 1e-9


def test_cancelled_standing_close_with_unknown_fills_stays_registered():
    """A cancelled standing close whose fills cannot be read must stay registered for retry, not be released as
    'all filled' (which drops the reservation before its fills are known)."""
    gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter())
    c.STANDING_CLOSES_FILE = TMP / "standing.json"
    oid = "777"
    gw._standing_closes = {"wallet|BTC": {"oid": oid, "size": 1.0, "side": "SELL", "coin": "BTC",
                                          "wallet": "0xw", "intent_id": "standing-1", "netted_size": 1.0}}
    gw._cancel_order = lambda exchange, sdk_coin, o: {"response": {"data": {"statuses": ["success"]}}}
    gw._exchange_client_for_coin = lambda coin: (object(), "BTC")
    c._XNET = FakeXnet(lambda payloads: [{"ok": False, "data": None} for _ in payloads])
    row = {**dict(gw._standing_closes["wallet|BTC"]), "sleeve_id": "wallet|BTC"}
    gone = gw._withdraw_standing_closes([row], None)
    assert gone == []
    assert "wallet|BTC" in gw._standing_closes
    assert gw._standing_closes["wallet|BTC"].get("withdraw_pending")


def test_stale_fill_does_not_withdraw_resting_entries():
    """A stale replayed fill must be rejected before anything is withdrawn from the exchange."""
    calls = []
    eng = c.LiveCopyCore.__new__(c.LiveCopyCore)
    eng.cfg = SimpleNamespace(wallet_admission=lambda w: "HOLD", master_switch_now=lambda: False)
    eng.ledger = SimpleNamespace(classify_leader_side_for_wallet=lambda w, coin, side: ("ENTRY", ""))
    eng.dedupe = SimpleNamespace(pre_enable=lambda w, t: False, processed=set(), processed_copy=set())
    eng._admission_hold_logged = set()
    eng.audit = SimpleNamespace(append_reconciliation=lambda *a, **k: None)
    eng._withdraw_and_own_resting_for_leader_fill = lambda fill: calls.append(fill.leader_fill_id)
    eng._hold_wallet_admission = lambda fill, admission: None
    old = c.stale_snapshot_replay_reason
    c.stale_snapshot_replay_reason = lambda fill, *a, **k: "STALE_TEST"
    fill = c.LeaderFill("stale-1", "0xleader", "BTC", "BUY", 100.0, 1.0, c.utc_now_ms(), "TEST", 0, {})
    try:
        eng._process_leader_fill_inner(fill)
    except Exception:
        pass  # later stages need a full core; only the withdrawal ordering is under test
    finally:
        c.stale_snapshot_replay_reason = old
    assert calls == []


def test_duplicate_fill_does_not_withdraw_resting_entries():
    calls = []
    eng = c.LiveCopyCore.__new__(c.LiveCopyCore)
    eng.cfg = SimpleNamespace(wallet_admission=lambda w: "HOLD", master_switch_now=lambda: False)
    eng.ledger = SimpleNamespace(classify_leader_side_for_wallet=lambda w, coin, side: ("ENTRY", ""))
    eng.dedupe = SimpleNamespace(pre_enable=lambda w, t: False, processed={"dup-1"}, processed_copy=set())
    eng._admission_hold_logged = set()
    eng.audit = SimpleNamespace(append_reconciliation=lambda *a, **k: None)
    eng._withdraw_and_own_resting_for_leader_fill = lambda fill: calls.append(fill.leader_fill_id)
    eng._hold_wallet_admission = lambda fill, admission: None
    old = c.stale_snapshot_replay_reason
    c.stale_snapshot_replay_reason = lambda fill, *a, **k: ""
    fill = c.LeaderFill("dup-1", "0xleader", "BTC", "BUY", 100.0, 1.0, c.utc_now_ms(), "TEST", 0, {})
    try:
        eng._process_leader_fill_inner(fill)
    except Exception:
        pass
    finally:
        c.stale_snapshot_replay_reason = old
    assert calls == []


# --- item (a): partial IOC reservation -> remainder transfer under one lock -------------------------------------
def _ioc_reservation(name, size=1.0):
    gw, ledger = _gateway_with_ledger(name)
    assert ledger.reserve_close("wallet|BTC", "ioc", size, size) == size
    return gw, ledger


def test_transfer_refused_keeps_full_original_protection():
    gw, ledger = _ioc_reservation("transfer_refused")
    moved = ledger.transfer_close_remainder("ioc", "ioc:remainder", 0.6, 0.5)  # filled 0.4 leaves 0.1 spare, not 0.6
    assert moved == 0.0
    assert ledger._close_reserved()["ioc"]["size"] == 1.0
    assert "ioc:remainder" not in ledger._close_reserved()


def test_transfer_moves_unfilled_part_with_no_protection_gap():
    gw, ledger = _ioc_reservation("transfer_ok")
    moved = ledger.transfer_close_remainder("ioc", "ioc:remainder", 0.6, 1.0)
    assert moved == 0.6
    res = ledger._close_reserved()
    assert abs(res["ioc"]["size"] - 0.4) < 1e-9          # filled part stays protected under the IOC id
    assert abs(res["ioc:remainder"]["size"] - 0.6) < 1e-9
    # the whole sleeve is still fully protected: no other close can take any of it
    assert ledger.reserve_close("wallet|BTC", "other", 1.0, 1.0) == 0.0


def test_transfer_crash_during_write_keeps_original_on_disk_and_in_memory():
    gw, ledger = _ioc_reservation("transfer_crash")
    old_write = c.atomic_write_json

    def boom(*_a, **_k):
        raise OSError("simulated crash during the single transfer write")

    c.atomic_write_json = boom
    try:
        try:
            ledger.transfer_close_remainder("ioc", "ioc:remainder", 0.6, 1.0)
        except OSError:
            pass
    finally:
        c.atomic_write_json = old_write
    assert ledger._close_reserved()["ioc"]["size"] == 1.0
    assert "ioc:remainder" not in ledger._close_reserved()
    reloaded = c.ManualLedger(path=ledger.path)
    assert reloaded._close_reserved()["ioc"]["size"] == 1.0
    assert "ioc:remainder" not in reloaded._close_reserved()


def test_standing_sizing_uses_transferred_remainder_without_second_reservation():
    """Written after the implementation (guard, not red-first): the standing close sizes against the remainder that
    transfer_close_remainder already reserved, and does not reserve it a second time."""
    gw, ledger = _ioc_reservation("sizing_transfer")
    assert ledger.transfer_close_remainder("ioc", "ioc:remainder", 0.6, 1.0) == 0.6
    gw._standing_closes = {}
    gw._sleeve_now = lambda _intent: 1.0
    intent = SimpleNamespace(intent_id="ioc:remainder", sleeve_id="wallet|BTC", copy_side="SELL")
    capped = gw._cap_close_wire_size(intent, 1.0, None, owned=1.0)
    assert abs(capped - 0.6) < 1e-9
    assert abs(ledger._close_reserved()["ioc:remainder"]["size"] - 0.6) < 1e-9


# --- strict-reader stuck-close guard: bounded retry, visible alert, never release, never block closes ------------
def _unknown_fill_gateway(name, attempts=0):
    gw, ledger = _gateway_with_ledger(name)
    c.STANDING_CLOSES_FILE = TMP / name / "standing.json"
    gw._standing_closes = {"wallet|BTC": {"oid": "777", "size": 1.0, "side": "SELL", "coin": "BTC",
                                          "wallet": "0xw", "intent_id": "standing-1", "netted_size": 1.0,
                                          "fills_unknown_attempts": attempts}}
    gw._cancel_order = lambda exchange, sdk_coin, o: {"response": {"data": {"statuses": ["success"]}}}
    gw._exchange_client_for_coin = lambda coin: (object(), "BTC")
    gw._resting_lock = __import__("threading").Lock()
    gw._sleeve_now = lambda _intent: 1.0
    c._XNET = FakeXnet(lambda payloads: [{"ok": False, "data": None} for _ in payloads])
    calls = []
    gw.audit = SimpleNamespace(append_reconciliation=lambda *a, **k: calls.append((a, k)))
    return gw, ledger, calls


def test_unreadable_fills_raise_a_visible_critical_alert_after_repeats():
    gw, ledger, calls = _unknown_fill_gateway("alert_after_repeats")
    for _ in range(3):
        row = {**dict(gw._standing_closes["wallet|BTC"]), "sleeve_id": "wallet|BTC"}
        gw._withdraw_standing_closes([row], None)
    critical = [k for a, k in calls if k.get("severity") == "CRITICAL"]
    assert critical, "no CRITICAL alert after repeated unreadable fills"
    assert critical[-1].get("exchange_order_id") == "777"


def test_unreadable_fills_do_not_block_other_closes():
    gw, ledger, calls = _unknown_fill_gateway("no_block", attempts=1)
    row = {**dict(gw._standing_closes["wallet|BTC"]), "sleeve_id": "wallet|BTC"}
    gw._withdraw_standing_closes([row], None)
    intent = SimpleNamespace(intent_id="next-close", sleeve_id="wallet|BTC", copy_side="SELL")
    assert gw._cap_close_wire_size(intent, 1.0, None, owned=1.0) == 1.0


def test_unreadable_fills_retry_is_bounded_and_stops_cancelling():
    gw, ledger, calls = _unknown_fill_gateway("bounded", attempts=12)
    gw._standing_closes["wallet|BTC"]["withdraw_pending"] = "fills unknown after cancel"
    cancels = []
    gw._cancel_order = lambda exchange, sdk_coin, o: cancels.append(o) or {"response": {"data": {"statuses": ["success"]}}}
    assert gw.retry_pending_withdrawal("standing", "wallet|BTC") == []
    assert cancels == []
    assert "wallet|BTC" in gw._standing_closes


def test_cancelled_standing_close_releases_its_remainder_reservation():
    """Regression (run4 P3): the standing close of a transferred remainder reserves under <intent>:remainder. Once the
    cancel is confirmed and its fills are read, that reservation must be released, or the next close is refused."""
    gw, ledger = _ioc_reservation("standing_release")
    assert ledger.transfer_close_remainder("ioc", "ioc:remainder", 0.6, 1.0) == 0.6
    ledger.settle_close("ioc:remainder", hold=True)
    c.STANDING_CLOSES_FILE = TMP / "standing_release" / "standing.json"
    gw._standing_closes = {"wallet|BTC": {"oid": "777", "size": 0.6, "side": "SELL", "coin": "BTC", "wallet": "0xw",
                                          "intent_id": "ioc", "reservation_id": "ioc:remainder",
                                          "netted_size": 0.6}}
    gw.audit = SimpleNamespace(append_reconciliation=lambda *a, **k: None)
    gw._resting_lock = __import__("threading").Lock()
    gw._cancel_order = lambda exchange, sdk_coin, o: {"response": {"data": {"statuses": ["success"]}}}
    gw._exchange_client_for_coin = lambda coin: (object(), "BTC")
    c._XNET = FakeXnet(lambda payloads: [{"ok": True, "data": {"order": {"order": {
        "status": "canceled", "origSz": "0.6", "sz": "0.6"}}}} for _ in payloads])
    row = {**dict(gw._standing_closes["wallet|BTC"]), "sleeve_id": "wallet|BTC"}
    gw._withdraw_standing_closes([row], None)
    assert "ioc:remainder" not in ledger._close_reserved()
    # the IOC's filled, unbooked 0.4 stays protected under its own id until booked: 1.0 - 0.4 is what is left
    assert ledger.reserve_close("wallet|BTC", "next-close", 1.0, 1.0) == 0.6


def test_held_unknown_fill_after_retry_cap_never_lets_a_later_close_exceed_sleeve():
    """Guard (12-10 follow-up): after the 12-attempt cap the standing row stays held, but it no longer blocks closes, and a
    later close of the same sleeve can never size beyond the sleeve (here 1.0) even when it asks for 2.0."""
    gw, ledger, calls = _unknown_fill_gateway("cap_then_close", attempts=12)
    gw._standing_closes["wallet|BTC"]["withdraw_pending"] = "fills unknown after cancel"
    row = {**dict(gw._standing_closes["wallet|BTC"]), "sleeve_id": "wallet|BTC"}
    gw._withdraw_standing_closes([row], None)
    intent = SimpleNamespace(intent_id="later-close", sleeve_id="wallet|BTC", copy_side="SELL")
    sent = gw._cap_close_wire_size(intent, 2.0, None, owned=2.0)
    assert 0.0 <= sent <= 1.0 + 1e-9, f"later close sized {sent} beyond sleeve 1.0"
