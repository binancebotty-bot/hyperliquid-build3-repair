"""R7 rule: max 10 followed wallets (websockets). An 11th websocket wallet is rejected loudly. Wallets beyond ten run on polling (Boss 18 Nov; supersedes exit-only beyond ten). Retired wallets are labelled exiting while holding positions, then leave the roster. Never propose raising it."""
from __future__ import annotations

import asyncio
import json
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as core
import HL_Copy_App_SSOT as app


def _leaders(n):
    return {
        f"0x{i:040x}": {"mode": "LIVE", "enabled": True,
                        "sender_alias": f"r7-leader-{i}", "enabled_at_ms": 1}
        for i in range(1, n + 1)
    }


@pytest.fixture
def config_path(tmp_path, monkeypatch):
    # All identities are synthetic. Use real on-disk config, not cfg._config.
    follower = "0x" + "f" * 40
    monkeypatch.setattr(app, "USER_WALLET", follower)
    monkeypatch.setattr(core, "USER_WALLET", follower)
    monkeypatch.setattr(core, "MAX_WALLETS", 10)
    monkeypatch.delenv("HL_LIVE_WS_RANK_CSV", raising=False)
    monkeypatch.setenv("HL_LIVE_POLL_ALL_ACTIVE", "1")
    monkeypatch.setenv("HL_LIVE_WS_ENABLED", "0")
    path = tmp_path / "live.json"
    monkeypatch.setattr(app, "LIVE_COPY_CONFIG_FILE", path)
    monkeypatch.setattr(app, "LIVE_COPY_AUDIT_DIR", tmp_path)
    monkeypatch.setattr(core, "LIVE_CONFIG_FILE", path)
    return path


def _write_config(path, wallets):
    config = {"wallets": wallets, "archived_wallets": {},
              "global_controls": {"send_mode": "OFF"}}
    path.write_text(json.dumps(config), encoding="utf-8")
    return config


def _eligible(config):
    wallets = config["wallets"]
    assert {w for w, row in wallets.items()
            if app.normalize_live_wallet_config(w, row)["service_eligible"]} == set(wallets)
    assert app._active_live_copy_wallet_count(config) == len(wallets)


def _poll_selector(cfg):
    # Real method/config, without constructing workers or launching the engine.
    engine = object.__new__(core.LiveCopyCore)
    engine.cfg = cfg
    engine.wallets = cfg.stream_wallets()
    return engine.poll_wallets()


def test_R7_ten_websocket_wallets_accepted_per_leader(config_path):
    leaders = _leaders(10)
    config = _write_config(config_path, leaders)
    _eligible(config)
    cfg = core.ConfigManager(config_path)
    assert not cfg.settings_fault
    assert cfg.active_wallets() == list(leaders)
    assert all(cfg.wallet_admission(w) == "" for w in leaders)
    ws = core.WSManager(cfg.stream_wallets, core.LeaderFillIngestor())
    assert ws.wallets_now() == list(leaders)


def test_R7_eleventh_websocket_wallet_rejected_loudly_per_leader(config_path):
    # Proposed local WS validation contract; reuse the existing app cap
    # reason, not a claim that WSManager already implements this exception.
    # Owner confirmation of the exact reason/interface is still required.
    # Explicit raw WS request, not an 11-wallet active REST roster.
    leaders = list(_leaders(11))
    ws = core.WSManager(leaders[:10], core.LeaderFillIngestor())
    assert ws.wallets_now() == leaders[:10]
    with pytest.raises((ValueError, RuntimeError), match=r"^MAX_WALLETS_EXCEEDED$"):
        core.WSManager(leaders, core.LeaderFillIngestor())


def test_R7_callable_websocket_provider_rejects_eleventh_after_init(config_path):
    # on_open and resubscribe both reread wallets_now(); exercise that
    # boundary with a provider that changes after successful construction.
    # Same proposed fail-loud reason as the explicit raw-list witness.
    leaders = list(_leaders(11))
    requested = leaders[:10]
    ws = core.WSManager(lambda: list(requested), core.LeaderFillIngestor())
    assert ws.wallets_now() == leaders[:10]
    requested.append(leaders[10])
    assert requested == leaders
    with pytest.raises((ValueError, RuntimeError), match=r"^MAX_WALLETS_EXCEEDED$"):
        ws.wallets_now()
    # Rejected oversize request must not poison the valid provider path.
    requested.pop()
    assert ws.wallets_now() == leaders[:10]


def test_R7_extra_active_wallet_admitted_without_extra_websocket(config_path):
    leaders = _leaders(11)
    addresses = list(leaders)
    first_ten = {w: leaders[w] for w in addresses[:10]}
    config = _write_config(config_path, first_ten)
    _eligible(config)
    extra = addresses[10]

    class Request:
        async def json(self):
            return {"wallet": extra, **leaders[extra]}

    # Actual add handler, no server, config is isolated on disk. This is an
    # ordinary active leader request, not an explicit 11th WS subscription.
    response = asyncio.run(app.add_live_config_wallet(Request()))
    body = json.loads(response.body)
    assert response.status_code == 200 and body["ok"], body
    persisted = json.loads(config_path.read_text(encoding="utf-8"))
    assert set(persisted["wallets"]) == set(addresses)
    _eligible(persisted)
    cfg = core.ConfigManager(config_path)
    assert cfg.active_wallets() == addresses
    assert cfg.stream_wallets() == addresses[:10]
    assert _poll_selector(cfg) == addresses
    assert cfg.wallet_mode(extra) == "ON" and cfg.wallet_admission(extra) == ""


def test_R7_wallets_after_ten_remain_pollable_per_leader(config_path, monkeypatch):
    leaders = _leaders(12)
    addresses = list(leaders)
    _write_config(config_path, leaders)
    cfg = core.ConfigManager(config_path)
    assert not cfg.settings_fault
    assert cfg.active_wallets() == addresses
    assert cfg.stream_wallets() == addresses[:10]
    assert all(cfg.wallet_admission(w) == "" for w in addresses)
    ws = core.WSManager(cfg.stream_wallets, core.LeaderFillIngestor())
    assert ws.wallets_now() == addresses[:10]
    selected = _poll_selector(cfg)
    assert selected == addresses
    assert set(selected) - set(ws.wallets_now()) == set(addresses[10:])

    now = 1_800_000_000_000
    requests = []
    expected = {w: i for i, w in enumerate(addresses, 1)}

    def fake_post(_url, *, json, timeout):
        assert json["type"] == "userFillsByTime"
        w = json["user"]
        requests.append(w)
        return SimpleNamespace(json=lambda: [{
            "coin": "BTC", "side": "B", "dir": "Open Long",
            "time": now - 1000, "px": "100000", "sz": ".002",
            "startPosition": "1", "tid": expected[w],
        }])

    monkeypatch.setattr(core, "requests", SimpleNamespace(post=fake_post))
    ingestor = core.LeaderFillIngestor()
    actual = []
    for wallet in selected:
        fills, status = ingestor.poll_hyperliquid_fills(wallet, now - 2000, now)
        assert status == "POLL_OK"
        actual.extend((f.leader_wallet, f.leader_fill_id) for f in fills)
    assert Counter(requests) == Counter(addresses)
    assert Counter(actual) == Counter(
        (w, f"hl-execution:{w}:{tid}") for w, tid in expected.items()
    )


def _roster(config, positions, health):
    rows = app._build_live_wallet_rows(
        config, [], [], positions, {}, health, live_fills=[]
    )
    assert len(rows) == len({row["wallet"] for row in rows})
    return {row["wallet"]: row for row in rows}


def test_R7_poll_only_wallet_not_attributed_to_shared_ws(config_path):
    leaders = _leaders(12)
    config = _write_config(config_path, leaders)
    _eligible(config)
    cfg = core.ConfigManager(config_path)
    followed = cfg.stream_wallets()
    assert followed == list(leaders)[:10]
    health = {
        "wallets": {w: {"current_status": "WS_OK", "last_message_ms": 1001} for w in followed},
        "ws_summary": {"ws_status": "WS_OK", "socket_open": True, "thread_alive": True,
                       "socket_opened_at_ms": 1000},
    }
    rows = _roster(config, {"by_wallet": {}}, health)
    assert set(rows) == set(leaders)
    # Healthy selected wallets must remain individually WS_OK; a blanket
    # POLLING label for every wallet must not satisfy this regression.
    for w in followed:
        assert rows[w]["conn_status"] == "WS_OK", w
        assert rows[w]["ws_subscription"] == "SUBSCRIBED", w
    assert {w for w, row in rows.items()
            if row["ws_subscription"] == "SUBSCRIBED"} == set(followed)
    for w in list(leaders)[10:]:
        assert rows[w]["conn_status"] == "POLLING"
        assert rows[w]["ws_subscription"] == "NOT_SUBSCRIBED"
    # Old or same-millisecond messages do not establish a current subscription.
    for prior_ms in (999, 1000):
        health["wallets"][followed[0]]["last_message_ms"] = prior_ms
        unacked = _roster(config, {"by_wallet": {}}, health)
        assert unacked[followed[0]]["ws_subscription"] == "SELECTED"
        assert unacked[followed[0]]["conn_status"] == "WS SELECTED"
        assert unacked[followed[1]]["ws_subscription"] == "SUBSCRIBED"


def test_R7_retired_wallet_exits_then_leaves_roster_per_leader(config_path):
    leaders = _leaders(12)
    retiring, other = list(leaders)[10:]
    config = _write_config(config_path, leaders)
    _eligible(config)
    # Actual removal handler archives the exact wallet; preserve the other
    # wallet's position in the same coin to catch shared-coin attribution.
    class Request:
        async def json(self):
            return {"wallet": retiring, "archive": True}

    response = asyncio.run(app.remove_live_config_wallet(Request()))
    assert response.status_code == 200 and json.loads(response.body)["ok"]
    config = json.loads(config_path.read_text(encoding="utf-8"))
    assert set(config["wallets"]) == set(leaders) - {retiring}
    assert retiring in config["archived_wallets"]
    positions = {"by_wallet": {
        retiring: {"BTC": {"signed_size": 2, "avg_entry_px": 100}},
        other: {"BTC": {"signed_size": 3, "avg_entry_px": 100}},
    }}
    rows = _roster(config, positions, {})
    assert rows[retiring]["mode_label"] == "Exiting"
    assert rows[retiring]["open_position_count"] == 1
    assert rows[retiring]["open_exposure"] == 200
    assert rows[other]["mode_label"] == "Live"
    assert rows[other]["open_position_count"] == 1
    assert rows[other]["open_exposure"] == 300
    positions["by_wallet"][retiring]["BTC"]["signed_size"] = 0
    flat = _roster(config, positions, {})
    assert flat[other] == rows[other]
    assert set(flat) == set(rows) - {retiring}
    for bad in (None, [], {"BTC": {}}, {"BTC": {"signed_size": "nan"}}):
        assert retiring in _roster(config, {"by_wallet": {retiring: bad}}, {})
    assert retiring in _roster(config, {"by_wallet": {}}, {})
    assert retiring not in _roster(config, {"by_wallet": {retiring: {}}}, {})


def test_R7_ws_rejects_duplicate_normalized_and_invalid_requests(config_path):
    first = '0x' + 'a' * 40
    with pytest.raises(ValueError, match=r'^INVALID_WS_WALLET_REQUEST$'):
        core.WSManager([first, first.upper()], core.LeaderFillIngestor())
    with pytest.raises(ValueError, match=r'^INVALID_WS_WALLET_REQUEST$'):
        core.WSManager(['not-a-wallet'], core.LeaderFillIngestor())
    with pytest.raises(ValueError, match=r'^MAX_WALLETS_EXCEEDED$'):
        core.WSManager([first] * 11, core.LeaderFillIngestor())
    assert core.WSManager([first.upper()], core.LeaderFillIngestor()).wallets_now() == [first]
    assert core.WSManager(['  ' + first.upper() + '  '], core.LeaderFillIngestor()).wallets_now() == [first]


def test_R7_ws_open_socket_never_subscribes_replacement_while_acks_delayed(config_path, monkeypatch):
    leaders = list(_leaders(11))
    requested = leaders[:10]
    ws = core.WSManager(lambda: list(requested), core.LeaderFillIngestor())
    sent, closed = [], []
    ws._app = SimpleNamespace(send=sent.append, close=lambda: closed.append(True))
    ws._socket_open = True
    ws._socket_opened_at_ms = 0
    monkeypatch.setattr(core, 'utc_now_ms', lambda: 100_000)
    unrelated = leaders[-1]
    def ack(typ, user):
        ws._on_message(json.dumps({'channel': 'subscriptionResponse', 'data': {'subscription': {'type': typ, 'user': user}}}))
    ack('userFills', unrelated)
    ack('trades', requested[0])
    assert ws._subscribed == set()
    ack('userFills', requested[0])
    ack('userFills', requested[0])
    assert ws._subscribed == {requested[0]}
    requested.append(unrelated)
    with pytest.raises(ValueError, match=r'^MAX_WALLETS_EXCEEDED$'):
        ws._resubscribe_missing()
    assert not sent and not closed
    requested.pop(0)
    ws._resubscribe_missing()
    assert not sent and closed == [True]
    assert ws.wallets == leaders[:10]


@pytest.mark.parametrize(('loss','scope','calls','expected'), [('', '', ['loss','scope'], ''), ('DAILY_LOSS_LIMIT_REACHED', '', ['loss'], 'DAILY_LOSS_LIMIT_REACHED'), ('', 'SCOPE_SWEEP_STALE', ['loss','scope'], 'SCOPE_SWEEP_STALE')])
def test_R7_hot_reload_overflow_does_not_short_circuit_safety(config_path, monkeypatch, loss, scope, calls, expected):
    class ReachedSafetyBoundary(BaseException):
        pass
    _write_config(config_path, _leaders(10))
    engine = object.__new__(core.LiveCopyCore)
    engine.cfg = core.ConfigManager(config_path)
    engine.wallets = engine.cfg.stream_wallets()
    assert len(engine.wallets) == 10
    engine.intent_builder = SimpleNamespace()
    engine.sender = SimpleNamespace(_owed_stuck_check=lambda: None, _consume_close_retry_rows=lambda: None, refresh_asset_universe=lambda: None, sender_key_invalid=False)
    engine.ws = SimpleNamespace(write_health=lambda: {})
    # Performance/reporting hooks run in run_cycle's finally after the intentional sentinel.
    engine.dedupe = SimpleNamespace(set_enable_times=lambda _times: None)
    engine.state_writer = SimpleNamespace(write=lambda *args, **kw: None, report_failure=lambda exc: pytest.fail(str(exc)))
    monkeypatch.setattr(core.ServiceStateWriter, 'active_exit_guard_state', staticmethod(lambda *args: {}))
    monkeypatch.setattr(core, '_LIVE_INTEGRITY_WRITER', SimpleNamespace(submit=lambda *args: None))
    engine.hot_send_workers = 1
    _write_config(config_path, _leaders(11))
    monkeypatch.setenv('HL_LIVE_GATES_ALERT_ONLY', '0')
    monkeypatch.setenv('HL_LIVE_BLOCK_ENTRIES_ON_UNRECONCILED_FILLS', '0')
    monkeypatch.setattr(core, '_validated_truth_stale_reason', lambda: '')
    monkeypatch.setattr(core, 'load_json', lambda _path, default: default)
    monkeypatch.setattr(core, 'copy_cursor_ms', lambda: 0)
    seen = []
    engine._daily_loss_block = lambda: (seen.append('loss'), loss)[1]
    engine._scope_sweep_block = lambda: (seen.append('scope'), scope)[1]
    engine._builder_dex_list_block = lambda: ''
    def stop_at_boundary():
        raise ReachedSafetyBoundary()
    engine._retry_close_recovery_rows = stop_at_boundary
    with pytest.raises(ReachedSafetyBoundary):
        engine.run_cycle(use_source_csv=False)
    assert seen == calls
    assert engine._entry_sends_blocked_reason == expected
    assert len(engine.wallets) == 10 and engine.poll_wallets() == list(_leaders(11))
