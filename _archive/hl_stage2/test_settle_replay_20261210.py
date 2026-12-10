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
