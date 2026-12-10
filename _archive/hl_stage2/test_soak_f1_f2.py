"""Focused regressions for the testnet F1/F2 incidents."""

import os
import threading
import types
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("HL_LIVE_ENV_FILE", "/nonexistent")

import HL_Live_Copy_Service_Core as core


def test_day_notional_fetch_keeps_successful_dex_when_another_dex_fails(monkeypatch):
    class Response:
        status_code = 200

        def __init__(self, body):
            self.body = body

        def json(self):
            return self.body

    default = [{"universe": [{"name": "BTC"}]}, [{"dayNtlVlm": "12000"}]]

    def post(_url, json, timeout):
        if json.get("dex") == "xyz":
            raise TimeoutError("temporary xyz failure")
        return Response(default)

    monkeypatch.setattr(core, "requests", types.SimpleNamespace(post=post))
    monkeypatch.setattr(core, "_LEARNED_DEXES", {"xyz"})
    monkeypatch.setattr(core, "DAY_VOLUME_FETCHER", None)

    values = core._fetch_day_notional_vals()

    assert values == {"BTC": 12000.0}


def test_unreadable_open_copies_with_one_critical_row_per_copied_open(monkeypatch):
    # Ruling 10 Dec (Boss): an unreadable 24h notional never blocks the leader's own open or add. The copy goes
    # through and writes a CRITICAL ALERT row on its send. Each copied open is loud; a readable read clears the state.
    monkeypatch.setattr(core, "_DAY_NOTIONAL_UNREADABLE_ALERTED", set())
    monkeypatch.setattr(core, "_UNREADABLE_COPY_ALERT_PENDING", set())
    monkeypatch.setattr(core, "_DAY_NOTIONAL_CACHE", {"ms": 0, "vals": {}})
    monkeypatch.setattr(core, "DAY_VOLUME_FETCHER", lambda: (_ for _ in ()).throw(RuntimeError("info down")))
    rows = []
    audit = SimpleNamespace(append_reconciliation=lambda event, status, **kwargs: rows.append(
        {"event": event, "status": status, **kwargs}
    ), has_fill_row=lambda _fill_id: False)
    live = core.LiveCopyCore.__new__(core.LiveCopyCore)
    live.audit = audit
    fill = SimpleNamespace(
        leader_wallet="0x" + "a" * 40, leader_fill_id="f1-unreadable", coin="xyz:NVDA",
        side="BUY",
    )
    intent = SimpleNamespace(
        fill=fill, intent_id="intent-f1", decision="COPY", reason="",
        notes="lifecycle=ENTRY", send_allowed=True, copy_side="BUY", copy_size=1.0,
    )
    cfg = core.ConfigManager.__new__(core.ConfigManager)
    cfg.config = {"global_controls": {"min_24h_notional_usd": 10000}}

    allowed, msg = cfg.liquidity_block("xyz:NVDA")
    assert allowed is True and "CRITICAL" in msg
    live._append_send_terminal(fill, intent, "SEND_FILLED")
    alerts = [row for row in rows if row["event"] == "ALERT"]
    assert len(alerts) == 1
    assert alerts[0]["severity"] == "CRITICAL"
    assert alerts[0]["terminal_state"] == "24H_NOTIONAL_UNREADABLE_COPY_ALLOWED"

    # A second copied open in the same unreadable spell is loud again.
    assert cfg.liquidity_block("xyz:NVDA")[0] is True
    live._append_send_terminal(fill, intent, "SEND_FILLED")
    assert len([row for row in rows if row["event"] == "ALERT"]) == 2

    # The read comes back: the unreadable state clears and the coin is no longer named as unreadable.
    monkeypatch.setattr(core, "DAY_VOLUME_FETCHER", lambda: {"XYZ:NVDA": 196.768})
    assert core.day_notional_usd("xyz:NVDA") == 196.768
    assert "XYZ:NVDA" not in core._DAY_NOTIONAL_UNREADABLE_ALERTED


def _bare_live(rows):
    live = core.LiveCopyCore.__new__(core.LiveCopyCore)
    live._idem_lock = threading.Lock()
    live._idem_accepted = set()
    live._queued_lock = threading.Lock()
    live._queued_keys = set()
    live._inflight = {}
    live._past_send_keys = set()
    live._deferred = {}
    live._stuck_dumped = set()
    live._defer_first_ms = {}
    live._fill_trace = lambda *_args, **_kwargs: None
    # Harness stub: the fill path reads wallet admission from cfg; no wallet is admission-held here.
    live.cfg = SimpleNamespace(wallet_admission=lambda *_args, **_kwargs: None)
    live._admission_hold_logged = set()
    live._rows_for_merged_siblings = lambda *_args, **_kwargs: None
    live.audit = SimpleNamespace(
        rows=rows,
        append_reconciliation=lambda event, status, **kwargs: rows.append(
            {"event": event, "status": status, **kwargs}
        ),
        has_durable_fill_row=lambda fill_id: any(r.get("leader_fill_id") == fill_id for r in rows),
    )
    return live


def test_stale_snapshot_has_one_terminal_row_and_is_handled(monkeypatch):
    monkeypatch.setattr(core, "PROCESS_STARTED_AT_MS", core.utc_now_ms())
    rows = []
    live = _bare_live(rows)
    live.dedupe = SimpleNamespace(pre_enable=lambda *_args: False)
    fill = core.LeaderFill(
        "f2-stale", "0x" + "a" * 40, "BTC", "BUY", 100.0, 0.1, 1,
        "WS_SNAPSHOT", 0, {"created_at_ms": 1},
    )

    # Any-age ruling: a stale WS snapshot copy is deferred to the durable cursor poll, never a terminal drop.
    # It is processed once here (one DEFERRED row) and is not marked handled, so the leader poll still owns the fill.
    assert live._process_leader_fill(fill)[1] == core.STALE_WS_SNAPSHOT_DEFERRED
    assert not live._already_handled(fill)
    stale_rows = [r for r in rows if r.get("leader_fill_id") == fill.leader_fill_id]

    assert len(stale_rows) == 1
    assert stale_rows[0]["terminal_state"] == core.STALE_WS_SNAPSHOT_DEFERRED
    assert not live._queued_keys


def test_terminal_blocked_exit_is_rowed_once_then_handled():
    rows = []
    live = _bare_live(rows)
    fill = core.LeaderFill("f2-no-sleeve", "0x" + "a" * 40, "BTC", "SELL", 100.0, 0.1, 1, "TEST")

    def terminal_exit(_fill, *_args):
        if not rows:
            live.audit.append_reconciliation(
                "OWNERSHIP_GATE", "OWNERSHIP_GATE_NO_MATCHING_WALLET_SLEEVE",
                leader_fill_id=fill.leader_fill_id,
                terminal_state="OWNERSHIP_GATE_NO_MATCHING_WALLET_SLEEVE",
            )
        return False, "OWNERSHIP_GATE_NO_MATCHING_WALLET_SLEEVE", None

    live._process_leader_fill_inner = terminal_exit

    assert live._process_leader_fill(fill)[1] == "OWNERSHIP_GATE_NO_MATCHING_WALLET_SLEEVE"
    assert live._already_handled(fill)
    assert live._dispatch_fill(fill)
    terminal_rows = [r for r in rows if r.get("leader_fill_id") == fill.leader_fill_id]

    assert len(terminal_rows) == 1
    assert not live._queued_keys
