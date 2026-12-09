"""Caller-level regressions for prepared sends and restart-safe close reservations."""
from __future__ import annotations

import ast
import os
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


def test_failed_prepared_write_never_sends():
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


def test_send_reserves_slot_then_persists_then_calls_exchange():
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
    assert events == ["reserve", "persist", "send"]
    assert str(exchange.calls[0]["cloid"]) == core.generate_cloid(intent.intent_id)


def every_order_callsite_has_cloid(source):
    tree = ast.parse(source)
    callsites = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and node.func.attr == "_place_order"
    ]
    return bool(callsites) and all(any(keyword.arg == "cloid" for keyword in call.keywords) for call in callsites)


def test_every_order_callsite_passes_a_cloid():
    source = Path(core.__file__).read_text(encoding="utf-8")
    assert every_order_callsite_has_cloid(source)


def test_mutation_omitting_retry_cloid_is_detected():
    source = Path(core.__file__).read_text(encoding="utf-8")
    mutated = source.replace(
        '"close_ioc_retry_exchange_started_ms", cloid=cloid,\n                                                   lifecycle=lifecycle)',
        '"close_ioc_retry_exchange_started_ms", lifecycle=lifecycle)', 1)
    assert mutated != source
    assert every_order_callsite_has_cloid(source)
    assert not every_order_callsite_has_cloid(mutated)


def test_closes_bypass_pacing_delay():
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


def test_close_reservation_survives_restart_and_reduces_wire_cap():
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


def test_failed_append_never_truncates_prior_rows(tmp_path, monkeypatch):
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


def test_successful_append_fsyncs_before_return(tmp_path, monkeypatch):
    syncs = []
    monkeypatch.setattr(core.os, "fsync", lambda descriptor: syncs.append(descriptor))
    core.append_csv(tmp_path / "durable.csv", ["id"], {"id": "prepared"})
    assert len(syncs) == 1
