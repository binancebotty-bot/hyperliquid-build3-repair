"""Contract checks for one runtime-state writer and one persisted cutoff."""
import json
import csv
import threading
import types
import pytest

import HL_Live_Copy_Service_Core as core


def test_state_commit_merges_owned_keys_without_dropping_other_writers(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    monkeypatch.setattr(core, "CORE_RUNTIME_STATE_FILE", path)
    path.write_text(json.dumps({"foreign": {"keep": 1}, "cursor": 3}), encoding="utf-8")
    writer = core.ServiceStateWriter()

    assert writer.commit_state(lambda state: state.update(cursor=4))
    assert json.loads(path.read_text(encoding="utf-8")) == {"foreign": {"keep": 1}, "cursor": 4}


def test_copy_cutoff_reads_seed_cutoff_for_wallet(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"seed": {"cutoff_ms": {"0xabc": 123}}}), encoding="utf-8")
    monkeypatch.setattr(core, "CORE_RUNTIME_STATE_FILE", path)

    assert core.copy_cutoff_ms("0xAbC") == 123
    path.write_text(json.dumps({"seed": {"cutoff_ms": "corrupt"}}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="malformed durable seed"):
        core.copy_cutoff_ms("0xAbC")


def test_pre_enable_releases_dedupe_lock_before_reading_shared_cutoff(tmp_path, monkeypatch):
    store = core.DedupeStore({}, state_dir=tmp_path)
    store.set_enable_times({"0xabc": 500})

    def cutoff(_wallet, _enabled_at_ms, _live_start_ms):
        assert not store._lock._is_owned()
        return 500

    monkeypatch.setattr(core, "copy_cutoff_ms", cutoff)
    assert store.pre_enable("0xabc", 499)


def test_enable_time_precedes_legacy_live_start_fallback(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(core, "CORE_RUNTIME_STATE_FILE", path)
    store = core.DedupeStore({"live_start_ms": 1000}, state_dir=tmp_path)
    store.set_enable_times({"0xabc": 500})

    assert not store.pre_enable("0xabc", 700)


def test_state_commit_refuses_malformed_seed_without_changing_bytes(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    raw = b'{"seed":{"cutoff_ms":"corrupt"},"foreign":1}'
    path.write_bytes(raw)
    monkeypatch.setattr(core, "CORE_RUNTIME_STATE_FILE", path)

    assert not core.ServiceStateWriter().commit_state(lambda state: state.update(cursor=4))
    assert path.read_bytes() == raw


def test_corrupt_manual_ledger_is_marked_unproven(tmp_path):
    path = tmp_path / "ledger.json"
    path.write_bytes(b"{broken")

    assert core.ManualLedger(path).load_failed


def test_constructor_rejects_corrupt_runtime_even_when_service_state_has_live_start(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "BASE_DIR", tmp_path)
    monkeypatch.setattr(core, "AUDIT_DIR", tmp_path)
    monkeypatch.setattr(core, "APPEND_ONLY_DIR", tmp_path)
    monkeypatch.setattr(core, "CORE_RUNTIME_STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(core, "SERVICE_STATE_FILE", tmp_path / "service.json")
    core.CORE_RUNTIME_STATE_FILE.write_text("{broken", encoding="utf-8")
    core.SERVICE_STATE_FILE.write_text(json.dumps({"live_start_ms": 123}), encoding="utf-8")

    with pytest.raises(RuntimeError, match="STATE_UNREADABLE"):
        core.LiveCopyCore()


def test_zero_authorization_marker_must_be_fresh_and_not_future(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "CORE_RUNTIME_STATE_FILE", tmp_path / "state.json")
    marker = tmp_path / "ZERO_AUTH.json"
    import test_seed_b_20261209 as launcher_contract
    launcher_contract.zero(core, "generation-123")
    shell = object.__new__(core.LiveCopyCore)
    assert shell._zero_auth_read() == (True, "generation-123")
    assert not marker.with_suffix(".json.tmp").exists()
    value = json.loads(marker.read_text(encoding="utf-8"))
    assert value["reset_id"] == value["generation_id"] == "generation-123"
    assert json.loads(core.CORE_RUNTIME_STATE_FILE.read_text(encoding="utf-8"))["zero_reset_id"] == value["generation_id"]
    value["written_at_ms"] = 1
    marker.write_text(json.dumps(value), encoding="utf-8")
    assert shell._zero_auth_read() == (False, None)
    value["written_at_ms"] = core.utc_now_ms() + 60_000
    marker.write_text(json.dumps(value), encoding="utf-8")
    assert shell._zero_auth_read() == (False, None)


def test_pristine_check_requires_positive_empty_audit_send_roster_owed_and_resting_proof(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "CORE_RUNTIME_STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(core, "ORDER_INTENTS_CSV", tmp_path / "intents.csv")
    monkeypatch.setattr(core, "SEND_ATTEMPTS_CSV", tmp_path / "sends.csv")
    monkeypatch.setattr(core, "LIVE_FILLS_CSV", tmp_path / "fills.csv")
    monkeypatch.setattr(core, "RECONCILIATION_CSV", tmp_path / "recon.csv")
    map_files = [tmp_path / f"{name}.json" for name in ("resting", "standing", "pending", "owed")]
    for key, path in zip(("RESTING_ENTRY_ORDERS_FILE", "STANDING_CLOSES_FILE", "PENDING_CLOSE_FILE", "OWED_CLOSES_FILE"), map_files):
        monkeypatch.setattr(core, key, path)
    shell = object.__new__(core.LiveCopyCore)
    shell.wallets = ["0xabc"]
    shell.dedupe = type("D", (), {"_lock": __import__("threading").RLock(), "processed": set(),
                                  "processed_copy": set(), "_pending_leader": set(),
                                  "_confirmed_leader": set()})()
    shell.ledger = type("L", (), {"_lock": threading.RLock(), "data": {"by_wallet": {}}})()
    monkeypatch.setattr(core, "iter_audit_history", lambda *a, **k: iter(()))
    monkeypatch.setattr(core, "iter_csv_rows", lambda *a, **k: iter(()))
    monkeypatch.setattr(core, "read_jsonl_records", lambda *a, **k: iter(()), raising=False)
    assert shell._provably_pristine("0xabc")
    monkeypatch.setattr(core, "iter_audit_history", lambda path: iter([{"leader_wallet": "0xabc"}])
                        if path == core.SEND_ATTEMPTS_CSV else iter(()))
    assert not shell._provably_pristine("0xabc")
    monkeypatch.setattr(core, "iter_audit_history", lambda *a, **k: iter(()))
    for path in map_files:
        path.write_text(json.dumps({"owed-position": {"owed": 1}}), encoding="utf-8")
        assert not shell._provably_pristine("0xabc")
        path.unlink()
    shell.ledger.data["by_wallet"]["0xabc"] = {"resting": 1}
    assert not shell._provably_pristine("0xabc")
    shell.ledger.data["by_wallet"].clear()
    shell.ledger.data["by_coin_net"] = {"BTC": 1}
    assert not shell._provably_pristine("0xabc")
    shell.ledger.data["by_coin_net"].clear()
    shell.ledger.load_failed = True
    assert not shell._provably_pristine("0xabc")


def test_legacy_live_start_marks_an_empty_wallet_as_recovery_state(tmp_path, monkeypatch):
    state = tmp_path / "state.json"
    state.write_text(json.dumps({}), encoding="utf-8")
    monkeypatch.setattr(core, "CORE_RUNTIME_STATE_FILE", state)
    shell = object.__new__(core.LiveCopyCore)
    shell.dedupe = type("D", (), {"_lock": threading.RLock(), "live_start_ms": 123, "processed": set(),
                                  "processed_copy": set(), "_pending_leader": set(),
                                  "_confirmed_leader": set()})()
    shell.ledger = type("L", (), {"_lock": threading.RLock(), "data": {"by_wallet": {}}})()
    monkeypatch.setattr(core, "iter_audit_history", lambda *a, **k: iter(()))
    for key in ("ORDER_INTENTS_CSV", "SEND_ATTEMPTS_CSV", "LIVE_FILLS_CSV", "RECONCILIATION_CSV"):
        monkeypatch.setattr(core, key, tmp_path / (key + ".csv"))
    for key in ("RESTING_ENTRY_ORDERS_FILE", "STANDING_CLOSES_FILE", "PENDING_CLOSE_FILE", "OWED_CLOSES_FILE"):
        monkeypatch.setattr(core, key, tmp_path / (key + ".json"))

    assert not shell._provably_pristine("0xabc")


def test_csv_ws_dispatch_and_reload_share_the_persisted_cutoff(tmp_path, monkeypatch):
    wallet = "0x" + "a" * 40
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"seed": {"cutoff_ms": {wallet: 500}}}), encoding="utf-8")
    monkeypatch.setattr(core, "CORE_RUNTIME_STATE_FILE", state)

    source = tmp_path / "fills.csv"
    with source.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["wallet", "coin", "side", "price", "size", "timestamp_ms"])
        writer.writeheader()
        writer.writerow({"wallet": wallet, "coin": "BTC", "side": "BUY", "price": 10, "size": 1, "timestamp_ms": 499})
        writer.writerow({"wallet": wallet, "coin": "BTC", "side": "BUY", "price": 10, "size": 1, "timestamp_ms": 500})
        writer.writerow({"wallet": wallet, "coin": "BTC", "side": "BUY", "price": 10, "size": 1, "timestamp_ms": 600})
    ingestor = core.LeaderFillIngestor()
    rows = ingestor.read_from_csv(source, [wallet], since_ms={wallet: core.copy_cutoff_ms(wallet)})
    assert [row.timestamp_ms for row in rows] == [500, 600]

    got = []
    enabled_at = 0
    ws = core.WSManager([wallet], ingestor, lambda fill: got.append(fill.timestamp_ms) or True,
                        cutoff_ms=lambda current: core.copy_cutoff_ms(current, enabled_at))
    ws._on_message(json.dumps({"user": wallet, "fills": [
        {"coin": "BTC", "side": "B", "px": "10", "sz": "1", "time": 499, "hash": "old"},
        {"coin": "BTC", "side": "B", "px": "10", "sz": "1", "time": 500, "hash": "new"},
    ]}))
    assert got == [500]
    assert [row.timestamp_ms for row in ws.drain()] == []

    store = core.DedupeStore({}, state_dir=tmp_path)
    store.set_enable_times({wallet: 600})  # hot config reload moves the same effective gate forward
    assert store.pre_enable(wallet, 599)
    assert not store.pre_enable(wallet, 600)
    enabled_at = store.wallet_enabled_ms[wallet]
    rows = ingestor.read_from_csv(source, [wallet], since_ms={wallet: core.copy_cutoff_ms(wallet, enabled_at)})
    assert [row.timestamp_ms for row in rows] == [600]
    ws._on_message(json.dumps({"user": wallet, "fills": [
        {"coin": "BTC", "side": "B", "px": "10", "sz": "1", "time": 599, "hash": "reload-old"},
        {"coin": "BTC", "side": "B", "px": "10", "sz": "1", "time": 600, "hash": "reload-new"},
    ]}))
    assert got == [500, 600]


def test_dispatch_applies_shared_cutoff_before_queueing(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"seed": {"cutoff_ms": {"0xabc": 500}}}), encoding="utf-8")
    monkeypatch.setattr(core, "CORE_RUNTIME_STATE_FILE", path)
    shell = types.SimpleNamespace(dedupe=types.SimpleNamespace(wallet_enabled_ms={}, live_start_ms=0))

    assert core.LiveCopyCore._dispatch_fill(shell, types.SimpleNamespace(leader_wallet="0xabc", timestamp_ms=499))


def test_ws_start_uses_shared_cutoff_for_active_wallet(tmp_path, monkeypatch):
    wallet = "0xabc"
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"seed": {"cutoff_ms": {wallet: 500}}}), encoding="utf-8")
    monkeypatch.setattr(core, "CORE_RUNTIME_STATE_FILE", path)
    monkeypatch.setattr(core, "websocket", object())
    started = []

    class Thread:
        def __init__(self, **kwargs):
            self.name = kwargs.get("name")

        def start(self):
            started.append(self.name)

    monkeypatch.setattr(core.threading, "Thread", Thread)
    ws = core.WSManager([wallet], core.LeaderFillIngestor(), cutoff_ms=lambda w: core.copy_cutoff_ms(w, 600))
    ws.enabled = True

    ws.start()

    assert started == ["HLCoreWS-shared", "HLCoreWS-heartbeat"]
