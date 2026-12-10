"""Red-first tests for the replay-lane residuals on integ 4cc3baeb (PR #8 comment 7576226913).

Each test runs alone: pytest test_replay_residuals_20261210.py::<name>. No network: the exchange boundary is faked.
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="replay_residuals_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_CONFIG_FILE": str(TMP / "live-config.json"),
    "HL_LIVE_ENV_FILE": str(TMP / "missing.env"), "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet", "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
})
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as c  # noqa: E402

SLEEVE = "wallet|BTC"


class FakeXnet:
    def __init__(self, responder):
        self.responder = responder

    def post_many(self, _fetcher, payloads, *_args):
        return self.responder(payloads)


def _fresh(name):
    root = TMP / name
    root.mkdir(parents=True, exist_ok=True)
    c.SEND_ATTEMPTS_CSV = root / "send_attempts.csv"
    c.STANDING_CLOSES_FILE = root / "standing.json"
    ledger = c.ManualLedger(root / "ledger.json")
    return root, ledger


def _gateway(ledger):
    gw = object.__new__(c.SenderGateway)
    gw.ledger = ledger
    gw.audit = SimpleNamespace(append_reconciliation=lambda *a, **k: None)
    gw._resting_lock = threading.Lock()
    gw._standing_closes = {}
    gw._recovery_intent_ids = set()
    return gw


# (4) pending row + terminal row for the same attempt count once ---------------------------------------------
def test_pending_and_terminal_rows_of_one_attempt_count_once():
    root, ledger = _fresh("attempt_once")
    ledger.reserve_close(SLEEVE, "att", 0.5, 1.0)
    ledger.settle_close("att", hold=True)
    writer = object.__new__(c.AuditLogWriter)
    base = {"intent_id": "att", "attempt_id": "A1", "cloid": "0x" + "9" * 32, "exchange_order_id": ""}
    c.AuditLogWriter.append_send_attempt(writer, {**base, "created_at_ms": "1", "status": "pending_send"})
    c.AuditLogWriter.append_send_attempt(writer, {**base, "created_at_ms": "2", "status": "ORDER_RESTING",
                                                  "exchange_order_id": "55"})
    queried = []

    def responder(payloads):
        out = []
        for p in payloads:
            queried.append(p["oid"])
            out.append({"ok": True, "data": {"order": {"order": {
                "status": "filled", "origSz": "0.5", "sz": "0.2"}}}})
        return out
    c._XNET = FakeXnet(responder)
    gw = _gateway(ledger)
    result = gw.recover_held_close_reservations_full_history(limit=8)
    assert len(queried) == 1, queried          # one attempt, one exchange query
    assert result["resolved"] == 1
    assert abs(ledger._close_reserved()["att"]["size"] - 0.3) < 1e-9  # filled 0.3 counted once, not twice


# (2) singular standing withdrawal must not release its reservation before fill proof -------------------------
def test_singular_withdrawal_keeps_reservation_when_fills_unproven():
    root, ledger = _fresh("singular_unproven")
    ledger.reserve_close(SLEEVE, "standing-intent", 0.6, 1.0)
    ledger.settle_close("standing-intent", hold=True)
    gw = _gateway(ledger)
    gw._standing_closes = {SLEEVE: {"oid": "777", "size": 0.6, "side": "SELL", "coin": "BTC", "sdk_coin": "BTC",
                                    "wallet": "0xw", "intent_id": "standing-intent", "netted_size": 0.0}}
    gw._cancel_order = lambda exchange, sdk_coin, oid: {"response": {"data": {"statuses": ["success"]}}}
    c._XNET = FakeXnet(lambda payloads: [{"ok": False, "data": None} for _ in payloads])  # fills unreadable
    gw.truth_refresh = None
    gw._owned_fill_size = lambda oid: 0.0
    intent = SimpleNamespace(intent_id="next-close", sleeve_id=SLEEVE, copy_side="SELL",
                             fill=SimpleNamespace(leader_wallet="0xw", coin="BTC", leader_fill_id="f1"))
    gw._withdraw_standing_close(None, intent, 1.0, None, {})
    assert "standing-intent" in ledger._close_reserved(), "reservation released before fill proof"


# (3) the early duplicate check also catches accepted and in-flight fills -------------------------------------
def _process_with_withdraw_probe(fill, accepted=(), inflight=()):
    calls = []
    eng = c.LiveCopyCore.__new__(c.LiveCopyCore)
    eng.cfg = SimpleNamespace(wallet_admission=lambda w: "HOLD", master_switch_now=lambda: False)
    eng.ledger = SimpleNamespace(classify_leader_side_for_wallet=lambda w, coin, side: ("ENTRY", ""))
    eng.dedupe = SimpleNamespace(pre_enable=lambda w, t: False, processed=set(), processed_copy=set())
    eng._admission_hold_logged = set()
    eng._idem_accepted = set(accepted)
    eng._inflight = {i: v for i, v in enumerate(inflight)}
    eng.audit = SimpleNamespace(append_reconciliation=lambda *a, **k: None)
    eng._withdraw_and_own_resting_for_leader_fill = lambda f: calls.append(f.leader_fill_id)
    eng._hold_wallet_admission = lambda f, a: None
    old = c.stale_snapshot_replay_reason
    c.stale_snapshot_replay_reason = lambda f, *a, **k: ""
    try:
        eng._process_leader_fill_inner(fill)
    except Exception:
        pass
    finally:
        c.stale_snapshot_replay_reason = old
    return calls


def _fill(fid):
    return c.LeaderFill(fid, "0xleader", "BTC", "BUY", 100.0, 1.0, c.utc_now_ms(), "TEST", 0, {})


def test_accepted_fill_does_not_withdraw_resting_entries():
    fill = _fill("acc-1")
    calls = _process_with_withdraw_probe(fill, accepted={"acc-1"})
    assert calls == []


def test_in_flight_fill_does_not_withdraw_resting_entries():
    fill = _fill("fly-1")
    calls = _process_with_withdraw_probe(fill, inflight=[("fly-1", 0, "t", "0xleader", "BTC")])
    assert calls == []


# (1) the standing send uses the reserved id, so its settle and its recovery find the same row ----------------
def test_standing_send_uses_the_reserved_remainder_id():
    root, ledger = _fresh("reserved_id")
    gw = _gateway(ledger)
    sent = []

    def place(exchange, sdk_coin, is_buy, size, px, tif, reduce_only, *a, **k):
        sent.append({"intent_id": k.get("intent") and k["intent"].intent_id, "cloid": k.get("cloid")})
        return {"status": "ok", "response": {"data": {"statuses": [{"resting": {"oid": 55}}]}}}
    gw._place_order = place
    gw._close_wire_plan = lambda intent, size, sz_dec, min_n, extra, **kw: (False, size, False)
    gw._exit_recovery_exists = lambda intent: False
    gw._fill_proven_owned = lambda intent: 1.0
    gw._resolve_coin = lambda coin: {"ok": False}
    gw._record_placed_order = lambda *a, **k: None
    gw.cfg = SimpleNamespace(master_switch_now=lambda: True)
    ledger.reserve_close(SLEEVE, "ioc", 1.0, 1.0)
    ioc = SimpleNamespace(intent_id="ioc", sleeve_id=SLEEVE, position_id="", copy_side="SELL", copy_size=1.0,
                          reduce_only_intended=True, reason="EXIT", notes="lifecycle=EXIT",
                          fill=SimpleNamespace(leader_wallet="0xw", coin="BTC", leader_fill_id="f1", price=100.0,
                                               side="SELL", size=1.0, raw={}),
                          position_direction_before="LONG", wallet_position_before=1.0)
    gw._queue_exit_recovery_if_needed(None, "BTC", ioc, 99.5, 1.0, {}, "no match", remainder=0.6, sz_dec=3)
    assert sent, "no standing order placed"
    assert sent[0]["intent_id"] == "ioc:remainder", sent


def test_own_thread_in_flight_entry_does_not_block_withdrawal():
    """The fill being processed is in _inflight under this thread. That is not a duplicate: a leader close must still
    withdraw and reclassify (regression seen in test_core_missed_entry_rule R2/R3)."""
    fill = _fill("own-1")
    eng = c.LiveCopyCore.__new__(c.LiveCopyCore)
    eng.dedupe = SimpleNamespace(processed=set())
    eng._idem_accepted = set()
    eng._inflight = {threading.get_ident(): ("own-1", 0, "t", "0xleader", "BTC")}
    assert eng._fill_already_handled(fill) is False
    eng._inflight = {threading.get_ident() + 1: ("own-1", 0, "t", "0xleader", "BTC")}  # another thread: a duplicate
    assert eng._fill_already_handled(fill) is True
