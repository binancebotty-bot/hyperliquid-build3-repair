"""Caller-level regressions for prepared sends and restart-safe close reservations."""
from __future__ import annotations

import ast
import copy
import os
import threading
import sys
import tempfile
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = Path(tempfile.mkdtemp(prefix="order_pacing_owed_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(TMP),
    "HL_LIVE_ENV_FILE": str(TMP / "none.env"),
    "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
})

import HL_Live_Copy_Service_Core as core  # noqa: E402

LEADER = "0x" + "d" * 40
FOLLOWER = "0x" + "c" * 40
RESOLVED = {
    "ok": True, "sdk_coin": "BTC", "sz_decimals": 3, "price_max_decimals": 2,
    "perp_dexs": [""], "sdk_order_compatible": True, "min_order_value_usd": 1.0,
    "min_size": 0.0, "status": "OK",
}


class FakeExchange:
    def __init__(self):
        self.calls = []

    def order(self, coin, is_buy, size, px, tif, reduce_only=False, cloid=None):
        self.calls.append({"coin": coin, "size": size, "cloid": cloid})
        return {"status": "ok", "response": {"data": {"statuses": [
            {"filled": {"totalSz": str(size), "avgPx": str(px), "oid": len(self.calls)}}
        ]}}}


def make_send():
    core.USER_WALLET = FOLLOWER
    # Harness (12-10): ENTRY sizing needs a fresh validated follower snapshot stamp that names the on-disk snapshot.
    _d = core.load_json(core.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {})
    _sid = str(_d.get("snapshot_id") or "harness-seed") if isinstance(_d, dict) else "harness-seed"
    if not (isinstance(_d, dict) and _d.get("snapshot_id")):
        core.atomic_write_json(core.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {**(_d if isinstance(_d, dict) else {}), "snapshot_id": _sid})
    core.COPY_POLL_STATE_FILE.write_text(__import__("json").dumps({"last_exchange_snapshot_refresh_ms": int(time.time() * 1000), "last_exchange_snapshot_id": _sid}))
    core.LIVE_CONFIG_FILE = TMP / "live_config.json"
    core.MIDS_FETCHER = lambda _payload: {"BTC": "100"}
    core.LEADER_MIDS_FETCHER = lambda _payload: {"BTC": "100"}
    core._FOLLOWER_MIDS.update(px={"BTC": 100.0}, ms=core.utc_now_ms(), scope=core.follower_dex_scope())
    core._LEADER_MIDS.update(px={"BTC": 100.0}, ms=core.utc_now_ms(), dexes=["", ""])
    core.atomic_write_json(core.LIVE_CONFIG_FILE, {
        "auto_send_enabled": True,
        "global_controls": {"send_mode": "ON", "marketable_bps": 20},
        "wallets": {LEADER: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 100}},
    })
    cfg = core.ConfigManager()
    ledger = core.ManualLedger(path=TMP / f"ledger_{time.time_ns()}.json")
    gateway = core.SenderGateway(cfg, core.AuditLogWriter(), ledger)
    exchange = FakeExchange()
    gateway._resolve_coin = lambda _coin: dict(RESOLVED)
    gateway._get_exchange_client = lambda *_a, **_k: exchange
    gateway._exchange_client_has_symbol = lambda *_a, **_k: True
    gateway._exchange_client_for_coin = lambda _coin: (exchange, "BTC")
    gateway._validate_final_wire_order = lambda *_a, **_k: (True, {})
    gateway._pre_exchange_asset_safety = lambda *_a, **_k: (True, {})
    fill = core.LeaderFill("pacing-fill", LEADER, "BTC", "BUY", 100.0, 1.0,
                           core.utc_now_ms(), "TEST", 0, {})
    intent = core.IntentBuilder(cfg, ledger).build(fill)
    os.environ["HL_LIVE_HL_PRIVATE_KEY"] = "0x" + "1" * 64
    saved_account, saved_exchange = core.HLAccount, core.HLExchange
    core.HLAccount, core.HLExchange = object, object
    return gateway, exchange, intent, saved_account, saved_exchange


def restore_sdk(saved_account, saved_exchange):
    core.HLAccount, core.HLExchange = saved_account, saved_exchange
    os.environ.pop("HL_LIVE_HL_PRIVATE_KEY", None)


def test_pac003_failed_prepared_write_never_sends():
    gateway, exchange, intent, saved_account, saved_exchange = make_send()
    gateway.audit.append_send_attempt = lambda *_a, **_k: (_ for _ in ()).throw(OSError("disk full"))
    try:
        ok, status, result = gateway._send_real(intent)
    finally:
        restore_sdk(saved_account, saved_exchange)
    assert not ok
    assert "AUDIT_WRITE_FAILED" in status
    assert result["exchange_called"] is False
    assert exchange.calls == []


def test_pac003_send_persists_before_exchange_call():
    gateway, exchange, intent, saved_account, saved_exchange = make_send()
    events = []
    reserve = gateway._reserve_exchange_order_slot
    begin = gateway._begin_pending_send

    def observed_reserve(*args, **kwargs):
        events.append("reserve")
        return reserve(*args, **kwargs)

    def observed_begin(*args, **kwargs):
        events.append("persist")
        return begin(*args, **kwargs)

    gateway._reserve_exchange_order_slot = observed_reserve
    gateway._begin_pending_send = observed_begin
    order = exchange.order

    def observed_order(*args, **kwargs):
        events.append("send")
        return order(*args, **kwargs)

    exchange.order = observed_order
    try:
        ok, status, _result = gateway._send_real(intent)
    finally:
        restore_sdk(saved_account, saved_exchange)
    assert ok and status == "ORDER_FILLED"
    assert events == ["persist", "reserve", "send"]
    prepared = [row for row in core.read_csv_rows(core.SEND_ATTEMPTS_CSV)
                if row.get("intent_id") == intent.intent_id and row.get("status") == "pending_send"]
    assert len(prepared) == 1, "one physical order must leave exactly one live prepared attempt"
    assert str(exchange.calls[0]["cloid"]) == prepared[-1]["cloid"]
    assert len(prepared[-1]["cloid"]) == 34 and prepared[-1]["cloid"].startswith("0x")


def every_order_callsite_has_durable_intent(source):
    tree = ast.parse(source)
    callsites = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and node.func.attr == "_place_order"
    ]
    return bool(callsites) and all(any(keyword.arg == "intent" for keyword in call.keywords) for call in callsites)


def test_ord002_every_order_callsite_passes_durable_intent():
    source = Path(core.__file__).read_text(encoding="utf-8")
    assert every_order_callsite_has_durable_intent(source)


def test_ord002_mutation_omitting_retry_intent_is_detected():
    source = Path(core.__file__).read_text(encoding="utf-8")
    mutated = source.replace(
        '"close_ioc_retry_exchange_started_ms", cloid=cloid,\n                                                   lifecycle=lifecycle, intent=intent)',
        '"close_ioc_retry_exchange_started_ms", cloid=cloid,\n                                                   lifecycle=lifecycle)', 1)
    assert mutated != source
    assert every_order_callsite_has_durable_intent(source)
    assert not every_order_callsite_has_durable_intent(mutated)


def test_pac004_closes_bypass_entry_pacing_delay():
    gateway, exchange, _intent, saved_account, saved_exchange = make_send()
    reservations = []
    sleeps = []

    def reserve(paced=True):
        reservations.append(paced)
        return core.utc_now_ms() + 10_000

    gateway._reserve_exchange_order_slot = reserve
    old_sleep = core.time.sleep
    core.time.sleep = lambda seconds: sleeps.append(seconds)
    try:
        gateway._place_order(exchange, "BTC", False, 1.0, 100.0, "Ioc", True,
                             cloid=core.generate_cloid("close-intent"), lifecycle="EXIT")
    finally:
        core.time.sleep = old_sleep
        restore_sdk(saved_account, saved_exchange)
    assert reservations == [False]
    assert sleeps == []


def test_set002_close_reservation_survives_restart_and_reduces_wire_cap():
    ledger_path = TMP / "restart-ledger.json"
    ledger = core.ManualLedger(path=ledger_path)
    owed_path = TMP / "restart-owed.json"
    wallet = LEADER
    coin = "BTC"
    sleeve_id = core.ManualLedger.sleeve_id(wallet, coin)
    ledger.sleeve(wallet, coin)["signed_size"] = 5.0
    ledger._recompute_net(ledger.data)
    assert ledger.reserve_close(sleeve_id, "first-close", 3.0, 5.0) == 3.0
    core.OwedCloseQueue(owed_path).add(wallet, coin, "SELL", 2.0, "owed-before-restart",
                                        core.utc_now_ms(), sleeve_after=5.0, held=True)

    restarted = core.ManualLedger(path=ledger_path)
    gateway = core.SenderGateway.__new__(core.SenderGateway)
    gateway.ledger = restarted
    gateway.owed = core.OwedCloseQueue(owed_path)
    gateway._standing_closes = {}
    gateway._sleeve_now = lambda _intent: 5.0
    gateway._floor_wire_size = lambda size, _decimals: size
    intent = type("IntentStub", (), {
        "fill": type("FillStub", (), {"leader_wallet": wallet, "coin": coin})(),
        "sleeve_id": sleeve_id,
        "copy_side": "SELL",
        "intent_id": "second-close",
    })()
    drain = gateway._held_resend(intent, 2.0, 3, {})
    assert drain == 2.0  # the owed close reloads after restart
    assert gateway._cap_close_wire_size(intent, 2.0 + drain, 3) == 2.0  # prior in-flight close leaves only 2


def test_aud003_failed_append_never_truncates_prior_rows(tmp_path, monkeypatch):
    path = tmp_path / "append.csv"
    fields = ["id", "value"]
    core.append_csv(path, fields, {"id": "original", "value": "kept"})
    original = path.read_bytes()
    real_open = Path.open
    injected = {"done": False}

    class PartialThenFailure:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            self.handle.__enter__()
            return self

        def __exit__(self, *args):
            return self.handle.__exit__(*args)

        def write(self, value):
            self.handle.write(value[:max(1, len(value) // 2)])
            self.handle.flush()
            injected["done"] = True
            raise OSError("disk full")

        def __getattr__(self, name):
            return getattr(self.handle, name)

    def partial_open(target, *args, **kwargs):
        handle = real_open(target, *args, **kwargs)
        if target == path and args and args[0] == "a" and not injected["done"]:
            return PartialThenFailure(handle)
        return handle

    monkeypatch.setattr(Path, "open", partial_open)
    monkeypatch.setattr(core.os, "truncate", lambda *_a: (_ for _ in ()).throw(AssertionError("truncate called")))
    with pytest.raises(OSError, match="disk full"):
        core.append_csv(path, fields, {"id": "failed", "value": "row"})
    assert path.read_bytes().startswith(original)
    assert len(path.read_bytes()) > len(original)


def test_aud003_successful_append_fsyncs_before_return(tmp_path, monkeypatch):
    syncs = []
    monkeypatch.setattr(core.os, "fsync", lambda descriptor: syncs.append(descriptor))
    core.append_csv(tmp_path / "durable.csv", ["id"], {"id": "prepared"})
    assert len(syncs) == 1


def test_pac001_delayed_durable_prepare_cannot_collapse_entry_wire_starts(monkeypatch):
    """PAC-001: actual entry calls remain spaced when durable prepare is slower than the reserved gap."""
    monkeypatch.setenv("HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS", "100")
    gateway, exchange, intent, saved_account, saved_exchange = make_send()
    second_intent = copy.copy(intent)
    second_intent.intent_id = "pacing-fill-second"
    starts = []
    order = exchange.order
    exchange.order = lambda *args, **kwargs: (starts.append(time.monotonic()), order(*args, **kwargs))[1]
    begin = gateway._begin_pending_send
    def slow_prepare(*args, **kwargs):
        result = begin(*args, **kwargs)
        time.sleep(0.20)  # durable fsync backlog exceeds the 100 ms entry interval
        return result

    gateway._begin_pending_send = slow_prepare
    results = []
    threads = [threading.Thread(target=lambda item=item: results.append(gateway._send_real(item)), daemon=True)
               for item in (intent, second_intent)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
        assert all(not thread.is_alive() for thread in threads)
    finally:
        restore_sdk(saved_account, saved_exchange)
    assert len(results) == 2 and all(row[0] for row in results)
    assert len(starts) == 2
    assert starts[1] - starts[0] >= 0.09


def test_pac002_long_entry_queue_keeps_full_monotonic_interval(monkeypatch):
    """PAC-002: a queue longer than five seconds cannot compress actual entry spacing."""
    monkeypatch.setenv("HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS", "5200")
    gateway, exchange, _intent, saved_account, saved_exchange = make_send()
    starts = []
    order = exchange.order
    exchange.order = lambda *args, **kwargs: (starts.append(time.monotonic()), order(*args, **kwargs))[1]
    try:
        gateway._place_order(exchange, "BTC", True, 1.0, 100.0, "Ioc", False)
        gateway._place_order(exchange, "BTC", True, 1.0, 100.0, "Ioc", False)
    finally:
        restore_sdk(saved_account, saved_exchange)

    assert len(starts) == 2
    assert starts[1] - starts[0] >= 5.1


def test_aud004_restart_reader_recovers_after_quoted_multibyte_short_tail(tmp_path):
    """ENG-007 / AUD-004: test_aud004_restart_reader_recovers_after_quoted_multibyte_short_tail keeps restart rows separate."""
    path = tmp_path / "recovery.csv"
    path.write_bytes('id,value\nbase,ok\npartial,"open cafÃ©\n'.encode("utf-8"))
    core.append_csv(path, ["id", "value"], {"id": "next", "value": "safe"})

    rows = core.read_csv_rows(path)
    assert [(row["id"], row["value"]) for row in rows] == [("base", "ok"), ("next", "safe")]


def test_aud006_reader_recovers_after_partial_utf8_byte(tmp_path):
    """ENG-007 / AUD-006: test_aud006_reader_recovers_after_partial_utf8_byte keeps restart decoding available."""
    path = tmp_path / "utf8-recovery.csv"
    assert [(row["id"], row["value"]) for row in core.read_csv_rows(path)] == []
    path.write_bytes('id,value\nbase,ok\npartial,cafÃ©'.encode("utf-8")[:-1])
    assert [(row["id"], row["value"]) for row in core.read_csv_rows(path)] == [("base", "ok")]
    core.append_csv(path, ["id", "value"], {"id": "next", "value": "safe"})

    rows = core.read_csv_rows(path)
    assert [(row["id"], row["value"]) for row in rows] == [("base", "ok"), ("next", "safe")]


def test_aud007_send_attempt_restart_reader_skips_partial_quoted_utf8_tail(tmp_path, monkeypatch):
    """AUD-007: malformed append tails cannot poison send-attempt recovery or invent pending ownership."""
    path = tmp_path / "send-attempts.csv"
    monkeypatch.setattr(core, "SEND_ATTEMPTS_CSV", path)
    monkeypatch.setattr(core, "_SEND_ROWS_CACHE", {
        "path": None, "ino": None, "size": 0, "mtime": None, "tail": b"", "fields": None,
        "rows": None, "recovery": None, "by_oid": None,
    })
    row = {field: "" for field in core.SEND_ATTEMPT_FIELDS}
    row.update(attempt_id="durable", intent_id="owned", status="pending_send", cloid="0x" + "1" * 32)
    core.append_csv(path, core.SEND_ATTEMPT_FIELDS, row)
    with path.open("ab") as stream:
        stream.write(b'phantom,"partial ' + bytes([0xE2]))
        stream.flush()
    next_row = dict(row, attempt_id="next", intent_id="next-owned", status="ORDER_REJECTED")
    core.append_csv(path, core.SEND_ATTEMPT_FIELDS, next_row)

    rows = core.send_attempt_rows()
    assert [(item["attempt_id"], item["intent_id"], item["status"]) for item in rows] == [
        ("durable", "owned", "pending_send"), ("next", "next-owned", "ORDER_REJECTED"),
    ]


def test_aud005_close_prepare_is_not_dropped_behind_a_slow_fsync(monkeypatch, tmp_path):
    """AUD-005 (revised 12-10 closes-never-blocked ruling): a close prepare is never dropped on the short lock bound.
    It waits through a slow fsync that clears inside the ordinary window, and its row lands."""
    path = tmp_path / "bounded-audit.csv"
    fsync_started = threading.Event()
    release_fsync = threading.Event()

    def delayed_fsync(_descriptor):
        fsync_started.set()
        release_fsync.wait(timeout=2)

    monkeypatch.setattr(core.os, "fsync", delayed_fsync)
    first = threading.Thread(target=lambda: core.append_csv(path, ["id"], {"id": "slow"}), daemon=True)
    first.start()
    assert fsync_started.wait(timeout=1)
    threading.Timer(0.6, release_fsync.set).start()  # the slow fsync clears after the old 0.3 s bound
    try:
        with core.close_prepare_lock_bound():
            core.append_csv(path, ["id"], {"id": "close"})  # must not raise
    finally:
        release_fsync.set()
        first.join(timeout=2)
    assert "close" in path.read_text(encoding="utf-8")


def test_set004_expired_unresolved_close_reservation_still_caps_same_sleeve(monkeypatch, tmp_path):
    """SET-004: age alone cannot release a close that may still be live at the exchange."""
    monkeypatch.setenv("HL_LIVE_CLOSE_RESERVATION_MAX_SEC", "1")
    path = tmp_path / "settle-expiry.json"
    ledger = core.ManualLedger(path=path)
    assert ledger.reserve_close("leader|BTC", "ambiguous-close", 1.0, 1.0) == 1.0
    ledger._close_reserved()["ambiguous-close"]["ts_ms"] = 1
    core.atomic_write_json(ledger._reserve_path, ledger._close_reserved())

    restarted = core.ManualLedger(path=path)
    assert restarted.reserve_close("leader|BTC", "valid-next-close", 1.0, 1.0) == 0.0


def test_set001_resting_ack_stays_reserved_across_restart(tmp_path):
    """SET-001: an accepted resting close still has fill risk after restart."""
    path = tmp_path / "set001-ledger.json"
    ledger = core.ManualLedger(path=path)
    assert ledger.reserve_close("leader|BTC", "resting", 1.0, 1.0) == 1.0
    owner = type("Owner", (), {"ledger": ledger})()
    intent = type("Intent", (), {"intent_id": "resting"})()
    send = lambda *_args: (True, "ORDER_RESTING", {"exchange_called": True, "oid": "123"})
    core._settles_close_reservation(send)(owner, intent)

    restarted = core.ManualLedger(path=path)
    assert restarted.reserve_close("leader|BTC", "next", 1.0, 1.0) == 0.0


def test_set003_reject_label_without_exchange_no_fill_proof_keeps_reservation(tmp_path):
    """SET-003: a status label alone cannot release a close reservation."""
    path = tmp_path / "set003-ledger.json"
    ledger = core.ManualLedger(path=path)
    assert ledger.reserve_close("leader|BTC", "rejected", 1.0, 1.0) == 1.0
    owner = type("Owner", (), {"ledger": ledger})()
    intent = type("Intent", (), {"intent_id": "rejected"})()
    send = lambda *_args: (False, "ORDER_REJECTED", {
        "exchange_called": True, "exchange_response": {},
    })
    core._settles_close_reservation(send)(owner, intent)

    restarted = core.ManualLedger(path=path)
    assert restarted.reserve_close("leader|BTC", "next", 1.0, 1.0) == 0.0


def test_set003_unknownoid_does_not_claim_all_scope_no_fill(monkeypatch):
    """SET-003: unknownoid from one status query is not proof that every dex has no fill.

    The contract is fail-closed: an unproven status raises, so the caller keeps the reservation held.
    """
    gateway = core.SenderGateway.__new__(core.SenderGateway)
    monkeypatch.setattr(core._XNET, "post_many", lambda *_a, **_k: [{"ok": True, "data": {"status": "unknownOid"}}])
    monkeypatch.setattr(core, "_follower_dex_names", lambda: None)
    with pytest.raises(RuntimeError, match="cannot prove close order absent"):
        gateway._close_reservation_order_status("123")

    # Dex scopes readable, but only one of the required open-orders reads came back: still unproven.
    monkeypatch.setattr(core, "_follower_dex_names", lambda: {"xyz"})
    with pytest.raises(RuntimeError, match="incomplete all-scope"):
        gateway._close_reservation_order_status("123")


@pytest.mark.parametrize(
    ("exchange_reply", "expected_next"),
    [
        ({"ok": True, "data": {"order": {"order": {"status": "open", "origSz": "1", "sz": "0.4"}}}}, 0.0),
        ({"ok": True, "data": {"order": {"order": {"status": "canceled", "origSz": "1", "sz": "0.4"}}}}, 0.4),
        ({"ok": False, "detail": "unreadable"}, 0.0),
    ],
)
def test_set001_003_exchange_status_preserves_open_partial_and_unreadable_caps(
    monkeypatch, tmp_path, exchange_reply, expected_next,
):
    """SET-001/003: status-query outcomes retain live risk and reserve the unbooked partial fill."""
    path = tmp_path / "status-ledger.json"
    ledger = core.ManualLedger(path=path)
    assert ledger.reserve_close("leader|BTC", "attempt", 1.0, 1.0) == 1.0
    owner = core.SenderGateway.__new__(core.SenderGateway)
    owner.ledger = ledger
    monkeypatch.setattr(core._XNET, "post_many", lambda *_a, **_k: [exchange_reply])
    intent = type("Intent", (), {"intent_id": "attempt"})()
    send = lambda *_args: (False, "ORDER_UNKNOWN", {"exchange_called": True, "oid": "42"})
    core._settles_close_reservation(send)(owner, intent)

    restarted = core.ManualLedger(path=path)
    assert restarted.reserve_close("leader|BTC", "next", 1.0, 1.0) == expected_next


def test_set005_restart_reconciles_terminal_close_before_capping_valid_close(tmp_path):
    """SET-005: a persisted accepted close is status-checked after restart so terminal risk cannot starve a new close."""
    path = tmp_path / "set005-ledger.json"
    ledger = core.ManualLedger(path=path)
    assert ledger.reserve_close("leader|BTC", "old-close", 1.0, 1.0) == 1.0
    reservation = ledger._close_reserved()["old-close"]
    reservation["attempts"] = [{
        "attempt_id": "old-attempt", "cloid": "0x" + "2" * 32, "oid": "42",
        "status": "ORDER_RESTING", "wire_size": 1.0, "filled_size": 0.0,
    }]
    core.atomic_write_json(ledger._reserve_path, ledger._close_reserved())

    restarted = core.ManualLedger(path=path)
    gateway = core.SenderGateway.__new__(core.SenderGateway)
    gateway.ledger = restarted
    gateway._standing_closes = {}
    gateway._sleeve_now = lambda _intent: 1.0
    gateway._floor_wire_size = lambda size, _decimals: size
    checked = []
    gateway._close_reservation_order_status = lambda oid: (checked.append(oid) or {"state": "absent", "filled_size": 0.0})
    intent = type("IntentStub", (), {"intent_id": "new-close", "sleeve_id": "leader|BTC", "copy_side": "SELL"})()

    capped = gateway._cap_close_wire_size(intent, 1.0, 3)

    # Integration review: the reconcile is not on the close-sizing path. The persisted close keeps its capacity
    # (fail closed) until the background pass has exchange evidence of a terminal state.
    assert checked == []
    assert capped == 0.0
    assert "old-close" in restarted._close_reserved()
    gateway._close_reservation_order_status = lambda oid: (checked.append(oid) or {
        "state": "absent", "filled_size": 0.0, "no_fill_proved": True})
    gateway._close_recovery_pass()
    assert checked == ["42"]
    assert "old-close" not in restarted._close_reserved()
    assert gateway._cap_close_wire_size(intent, 1.0, 3) == 1.0


def test_set006_accepted_close_identity_survives_restart_until_terminal_status():
    """SET-006: the physical SDK cloid is durable before send and an accepted OID remains capped across restart."""
    gateway, exchange, intent, saved_account, saved_exchange = make_send()
    intent.intent_id = "set006-close"
    intent.reason = "EXIT"
    intent.notes = "lifecycle=EXIT; test close"
    intent.copy_side = "SELL"
    intent.reduce_only_intended = True
    intent.sleeve_id = "leader|BTC"
    gateway.ledger.reserve_close(intent.sleeve_id, intent.intent_id, 1.0, 1.0)
    intent.cloid_before_exchange = []
    exchange_reply = {"status": "ok", "response": {"data": {"statuses": [{"resting": {"oid": 88}}]}}}

    def observe_order(_coin, _is_buy, _size, _px, _tif, reduce_only=False, cloid=None):
        attempts = gateway.ledger._close_reserved()[intent.intent_id]["attempts"]
        intent.cloid_before_exchange.append((str(cloid), dict(attempts[-1])))
        return exchange_reply

    exchange.order = observe_order
    timing = {}
    try:
        response = gateway._place_order(exchange, "BTC", False, 1.0, 100.0, "Gtc", True,
                                        timing=timing, cloid="0x" + "3" * 32, lifecycle="EXIT", intent=intent)
    finally:
        restore_sdk(saved_account, saved_exchange)
    assert response == exchange_reply
    sent_cloid, before_send = intent.cloid_before_exchange[0]
    assert before_send["status"] == "pending_send" and before_send["cloid"] == sent_cloid

    restarted = core.ManualLedger(path=gateway.ledger.path)
    recovered = core.SenderGateway.__new__(core.SenderGateway)
    recovered.ledger = restarted
    recovered._standing_closes = {}
    recovered._sleeve_now = lambda _intent: 1.0
    recovered._floor_wire_size = lambda size, _decimals: size
    recovered._close_reservation_order_status = lambda reference: (assert_reference(reference, "88") or {
        "state": "open", "filled_size": 0.0})
    next_intent = type("IntentStub", (), {"intent_id": "next-close", "sleeve_id": "leader|BTC", "copy_side": "SELL"})()
    assert recovered._cap_close_wire_size(next_intent, 1.0, 3) == 0.0
    recovered._close_reservation_order_status = lambda reference: (assert_reference(reference, "88") or {
        "state": "absent", "filled_size": 0.0, "no_fill_proved": True})
    recovered._close_recovery_pass()
    assert recovered._cap_close_wire_size(next_intent, 1.0, 3) == 1.0


def assert_reference(actual, expected):
    assert actual == expected
    return False


def test_set003_terminal_exchange_reject_is_the_only_no_fill_release_producer():
    """SET-003: a parsed terminal error response emits durable no-fill evidence only without an accepted OID."""
    response = {"status": "ok", "response": {"data": {"statuses": [{"error": "price too aggressive"}]}}}

    assert core.SenderGateway._settlement_evidence("ORDER_REJECTED", "", response) == {
        "terminal_reject": True, "no_fill_proved": True, "oid_accepted": False,
    }
    assert core.SenderGateway._settlement_evidence("ORDER_REJECTED", "123", response) == {
        "terminal_reject": False, "no_fill_proved": False, "oid_accepted": True,
    }


def test_set003_real_send_persists_exchange_reject_proof_and_releases_after_restart():
    """SET-003: the real send path writes exchange-derived no-fill evidence before releasing the reservation."""
    gateway, exchange, intent, saved_account, saved_exchange = make_send()
    intent.sleeve_id = "leader|BTC"
    gateway.ledger.reserve_close(intent.sleeve_id, intent.intent_id, 1.0, 1.0)
    exchange.order = lambda *_a, **_k: {
        "status": "ok", "response": {"type": "order", "data": {"statuses": [{"error": "insufficient margin"}]}}
    }
    try:
        ok, status, result = gateway._send_real(intent)
    finally:
        restore_sdk(saved_account, saved_exchange)

    assert not ok and status == "ORDER_REJECTED"
    assert result["settlement_evidence"] == {
        "terminal_reject": True, "no_fill_proved": True, "oid_accepted": False,
    }
    restarted = core.ManualLedger(path=gateway.ledger.path)
    assert restarted.reserve_close(intent.sleeve_id, "next-close", 1.0, 1.0) == 1.0


def test_ord001_ioc_retry_has_its_own_prepared_cloid_and_wire_parameters(monkeypatch):
    """ORD-001: changed-price retries need a new durable attempt identity before the SDK call."""
    monkeypatch.setenv("HL_LIVE_ENTRY_IOC_RETRY_BPS", "200")
    gateway, exchange, intent, saved_account, saved_exchange = make_send()
    responses = [
        {"status": "ok", "response": {"type": "order", "data": {"statuses": [{"error": "could not immediately match"}]}}},
        {"status": "ok", "response": {"type": "order", "data": {"statuses": [{"filled": {"totalSz": "1", "avgPx": "100", "oid": 77}}]}}},
    ]
    calls = []

    def sequenced_order(coin, is_buy, size, price, tif, reduce_only=False, cloid=None):
        rows = core.read_csv_rows(core.SEND_ATTEMPTS_CSV)
        pending = [row for row in rows if row.get("intent_id") == intent.intent_id and row.get("status") == "pending_send"]
        calls.append((cloid, size, price, tif["limit"]["tif"], pending[-1] if pending else None))
        return responses.pop(0)

    exchange.order = sequenced_order
    try:
        ok, status, _result = gateway._send_real(intent)
    finally:
        restore_sdk(saved_account, saved_exchange)

    assert ok and status == "ORDER_FILLED"
    raw_ids = [value.to_raw() if callable(getattr(value, "to_raw", None)) else str(value) for value, *_ in calls]
    assert len(calls) == 2 and raw_ids[0] != raw_ids[1]
    assert all(row is not None and row.get("cloid") == raw_id for row, raw_id in zip((call[4] for call in calls), raw_ids)), repr(calls)
    assert calls[0][1:4] != calls[1][1:4]
    attempt_ids = [call[4]["attempt_id"] for call in calls]
    assert len(set(attempt_ids)) == 2
    rows = [row for row in core.read_csv_rows(core.SEND_ATTEMPTS_CSV)
            if row.get("attempt_id") in attempt_ids and row.get("status") != "pending_send"]
    assert {row["attempt_id"]: row["status"] for row in rows} == {
        attempt_ids[0]: "ORDER_REJECTED", attempt_ids[1]: "ORDER_FILLED",
    }
    assert [float(call[4]["limit_price"]) for call in calls] == [call[2] for call in calls]


def test_ord005_changed_price_size_or_tif_persists_distinct_execution_records(monkeypatch, tmp_path):
    """ORD-005: test_ord005_changed_price_size_or_tif_persists_distinct_execution_records binds each payload to its own cloid."""
    path = tmp_path / "distinct-attempts.csv"
    monkeypatch.setattr(core, "SEND_ATTEMPTS_CSV", path)
    monkeypatch.setattr(core, "_SEND_ROWS_CACHE", {
        "path": None, "ino": None, "size": 0, "mtime": None, "tail": b"", "fields": None,
        "rows": None, "recovery": None, "by_oid": None,
    })
    gateway, exchange, intent, saved_account, saved_exchange = make_send()
    try:
        # One send's successive physical orders share its timing (as the IOC retry and rest paths do).
        shared_timing: dict = {}
        for size, price, tif in ((1.0, 100.0, "Ioc"), (1.0, 101.0, "Ioc"),
                                 (0.9, 100.0, "Ioc"), (1.0, 100.0, "Gtc")):
            gateway._place_order(exchange, "BTC", True, size, price, tif, False,
                                 timing=shared_timing, cloid=core.generate_cloid(f"{intent.intent_id}:{size}:{price}:{tif}"),
                                 intent=intent)
    finally:
        restore_sdk(saved_account, saved_exchange)

    rows = [row for row in core.read_csv_rows(path)
            if row.get("intent_id") == intent.intent_id and row.get("status") == "pending_send"]
    assert len(rows) == 4
    assert len({row["attempt_id"] for row in rows}) == 4
    assert len({row["cloid"] for row in rows}) == 4
    assert {(float(row["copy_size"]), float(row["limit_price"]), row["order_type"]) for row in rows} == {
        (1.0, 100.0, "PHYSICAL_IOC"), (1.0, 101.0, "PHYSICAL_IOC"),
        (0.9, 100.0, "PHYSICAL_IOC"), (1.0, 100.0, "PHYSICAL_GTC"),
    }


def test_eng007_partial_ioc_then_gtc_recovery_keeps_distinct_durable_identity(monkeypatch, tmp_path):
    """ORD-005 / ORD-006 / ENG-007: test_eng007_partial_ioc_then_gtc_recovery_keeps_distinct_durable_identity reserves and recovers separately."""
    path = tmp_path / "partial-ioc-recovery.csv"
    monkeypatch.setattr(core, "SEND_ATTEMPTS_CSV", path)
    monkeypatch.setattr(core, "_SEND_ROWS_CACHE", {
        "path": None, "ino": None, "size": 0, "mtime": None, "tail": b"", "fields": None,
        "rows": None, "recovery": None, "by_oid": None,
    })
    gateway, exchange, intent, saved_account, saved_exchange = make_send()
    intent.copy_side = "SELL"
    intent.reduce_only_intended = True
    intent.copy_size = 1.0
    intent.sleeve_id = "leader|BTC"
    # Harness gap: the real send path reserves the close before the IOC goes out; the recovery remainder needs that reservation.
    gateway.ledger.reserve_close(intent.sleeve_id, intent.intent_id, 1.0, 1.0)
    gateway.ledger.sleeve = lambda *_args: {"signed_size": 1.0}
    gateway.ledger.coin_net = lambda *_args: 0.0
    gateway.ledger.update_close_attempt = lambda *_args, **_kwargs: None
    gateway.ledger.record_close_attempt = lambda *_args, **_kwargs: None
    gateway.cfg.master_switch_now = lambda: True
    gateway._exit_recovery_exists = lambda *_args: False
    gateway._resolve_coin = lambda *_args: {"ok": False}
    gateway._close_wire_plan = lambda _intent, size, *_args, **_kwargs: (False, size, "")
    gateway._record_placed_order = lambda *_args, **_kwargs: None
    replies = iter((
        {"status": "ok", "response": {"data": {"statuses": [
            {"filled": {"totalSz": "0.4", "avgPx": "100", "oid": 41}}
        ]}}},
        {"status": "ok", "response": {"data": {"statuses": [{"resting": {"oid": 42}}]}}},
    ))
    exchange.order = lambda *_args, **_kwargs: next(replies)
    timing = {}
    try:
        partial = gateway._place_order(exchange, "BTC", False, 1.0, 100.0, "Ioc", True,
                                       timing=timing, cloid=core.generate_cloid(f"{intent.intent_id}:ioc:1.0:100.0"),
                                       lifecycle="EXIT", intent=intent)
        assert gateway._filled_size(partial) == 0.4
        gateway._queue_exit_recovery_if_needed(
            exchange, "BTC", intent, 100.0, 1.0, partial, "partial IOC fill", remainder=0.6, sz_dec=3,
        )
    finally:
        restore_sdk(saved_account, saved_exchange)

    # Replay residual (1): the standing GTC is sent under the reserved remainder id, so its send row carries that id.
    own_ids = {intent.intent_id, f"{intent.intent_id}:remainder"}
    rows = [row for row in core.read_csv_rows(path)
            if row.get("intent_id") in own_ids and row.get("status") == "pending_send"]
    assert [(row["order_type"], float(row["copy_size"]), float(row["limit_price"])) for row in rows] == [
        ("PHYSICAL_IOC", 1.0, 100.0), ("PHYSICAL_GTC", 0.6, 100.0),
    ]
    assert len({row["attempt_id"] for row in rows}) == 2
    assert len({row["cloid"] for row in rows}) == 2
