#!/usr/bin/env python3
"""Red-first invariant tests for the RESTART-CRITICAL ``gap-health`` batch.

Batch: ``gap-health`` (docs/final-run-plan-20261209 GAP_BATCHES.csv).

Rows covered, with the invariant each test names in its docstring:

* HEALTH-001  WS health visible.
  Invariant: per-wallet WS state, staleness and reconnects are visible, and a
  wallet silent longer than ``HL_LIVE_WS_SUBSCRIBED_STALE_MS`` is flagged.
  Invariant source: Core's acknowledged-wallet silence policy /
  FAILURES EXC-009.

* HEALTH-002  Follower truth freshness visible.
  Invariant: the age of the last MASTER truth read is visible, and stale truth
  produces the configured cycle-gate alert.
  Invariant source: FAILURES EXC-001 / FAILURES EXC-019.

* HEALTH-004  Local failure isolation.
  Invariant: one bad wallet/symbol/API response blocks only that key; only the
  five account-wide hazards are global stops
  (G1 sender lease not held, G2 signer/follower identity unproven,
  G3 follower truth unavailable, G4 operator mode OFF, G5 canonical config
  unloadable). ``LOCAL_FAILURES_PROMOTED_TO_GLOBAL_OFF = 0``.
  Invariant source: GUT I10 / BUILD4_FINAL_AUTHORITY_MAP.md "Failure scope".

These are OFFLINE tests: every run uses a temp audit dir and fake ingestors, no
network, no real live config and no orders. They assert the stated invariant;
where the current engine has not implemented it the test is expected to fail
red-first (that failure is the finding, never a reason to edit production code).
"""

import os
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# Point the engine at a throwaway dir *before* import: importing must never see
# the real audit folder, live config, keys or the live data folder.
_TMP = Path(tempfile.mkdtemp(prefix="gap_health_"))
os.environ.update(
    {
        "HL_LIVE_AUDIT_DIR": str(_TMP),
        "HL_LIVE_ENV_FILE": "/nonexistent",
        "HL_LIVE_WS_ENABLED": "0",
        "HL_LEADER_NETWORK": "mainnet",
        "HL_FOLLOWER_NETWORK": "testnet",
        "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
        "HL_LIVE_PREWARM_SYMBOL_META": "0",
        "HL_LIVE_PREWARM_SDK_CLIENT": "0",
    }
)
os.environ.pop("HL_LIVE_GATES_ALERT_ONLY", None)

import HL_Live_Copy_Service_Core as engine  # noqa: E402
import _harness_dex_list  # noqa: E402,F401  (test harness: seeds the follower perpDexs list, no network)

HL_LIVE_WS_SUBSCRIBED_STALE_MS = 120000

ACCOUNT_WIDE_HAZARDS = {
    "G1_sender_lease_not_held",
    "G2_signer_identity_unproven",
    "G3_follower_truth_unavailable",
    "G4_operator_mode_off",
    "G5_canonical_config_unloadable",
}


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _seed_fresh_truth(stamp_ms: int, snapshot_id: str = "snap-fresh") -> None:
    """A complete read: the stamp and the snapshot on disk carry the same identity."""
    engine.atomic_write_json(engine.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"snapshot_id": snapshot_id})
    engine.atomic_write_json(engine.COPY_POLL_STATE_FILE, {
        "last_copy_poll_ms": stamp_ms, "last_exchange_snapshot_refresh_ms": stamp_ms,
        "last_exchange_snapshot_id": snapshot_id,
    })


def _setup_engine_paths(root: Path) -> None:
    """Re-point every engine file global at ``root`` so a test never touches live state."""
    engine.AUDIT_DIR = root / "audit"
    engine.APPEND_ONLY_DIR = engine.AUDIT_DIR / "append_only"
    engine.CORE_RUNTIME_STATE_FILE = engine.AUDIT_DIR / "clean_core_runtime_state.json"
    engine.LIVE_CONFIG_FILE = engine.AUDIT_DIR / "live_config_file.json"
    engine.SERVICE_STATE_FILE = engine.AUDIT_DIR / "live_service_state.json"
    engine.LIVE_WS_HEALTH_FILE = engine.AUDIT_DIR / "live_ws_health.json"
    engine.MANUAL_LIVE_POSITIONS_FILE = engine.AUDIT_DIR / "manual_live_positions.json"
    engine.EXCHANGE_ACCOUNT_SNAPSHOT_FILE = (
        engine.AUDIT_DIR / "exchange_account_snapshot.json"
    )
    engine.LIVE_INTEGRITY_STATUS_FILE = engine.AUDIT_DIR / "live_integrity_status.json"
    engine.COPY_POLL_STATE_FILE = engine.AUDIT_DIR / "copy_poll_state.json"
    engine.ORDER_INTENTS_CSV = engine.APPEND_ONLY_DIR / "order_intents.csv"
    engine.SEND_ATTEMPTS_CSV = engine.APPEND_ONLY_DIR / "send_attempts.csv"
    engine.LIVE_FILLS_CSV = engine.APPEND_ONLY_DIR / "live_fills.csv"
    engine.RECONCILIATION_CSV = engine.APPEND_ONLY_DIR / "reconciliation.csv"
    engine.ERRORS_CSV = engine.APPEND_ONLY_DIR / "errors.csv"
    engine.RAW_LEADER_FILLS_CSV = root / "raw_live_fills.csv"
    engine.MANUAL_WALLETS_FILE = root / "manual_wallets.txt"
    engine.WALLET_GATE_FILE = root / "wallet_gate.json"
    engine.UI_STATE_FILE = root / "ui_state.json"
    engine.FORBIDDEN_LIVE_POSITIONS_FILE = engine.AUDIT_DIR / "live_positions.json"
    engine.FORBIDDEN_WOULD_SEND_ORDERS_CSV = (
        engine.APPEND_ONLY_DIR / "would_send_orders.csv"
    )
    engine.ensure_dirs()


def _write_config(wallets, *, blocklist=None, auto_send=False):
    engine.atomic_write_json(
        engine.LIVE_CONFIG_FILE,
        {
            "auto_send_enabled": auto_send,
            "wallets": {
                w: {
                    "enabled": True,
                    "sender_alias": f"alias-{w}",
                    "mode": "ON",
                    "copy_mode": "fixed",
                    "fixed_notional": 100,
                }
                for w in wallets
            },
            "global_controls": {
                "min_notional": 1,
                "max_order_notional_usd": 0,
                "marketable_bps": 25,
                "symbol_blocklist": list(blocklist or []),
            },
        },
    )


def _wait_for_state(predicate, timeout=5.0):
    """The service heartbeat is written by a background writer; wait for it to land."""
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        last = engine.load_json(engine.SERVICE_STATE_FILE, {})
        if predicate(last):
            return last
        time.sleep(0.05)
    return last


class _AliveThread:
    """Stands in for the WS thread so ``write_health`` sees an open socket."""

    def is_alive(self):
        return True


def _fake_ws(wallet, silence_ms):
    ws = object.__new__(engine.WSManager)
    ws._wallet_source = [wallet]
    ws.wallets = [wallet]
    ws.enabled = True
    ws._socket_open = True
    ws._socket_opened_at_ms = engine.utc_now_ms() - 120000
    ws._subscribed = {wallet}
    ws.last_msg_ms = {wallet: engine.utc_now_ms() - silence_ms}
    ws.last_error = {}
    ws._reconnect_count = 4
    ws._thread = _AliveThread()
    ws._last_ping_ms = 0
    ws._last_pong_ms = 0
    ws._heartbeat_interval = 25.0
    ws._message_errors = 0
    ws._refusals = 0
    ws._last_refusal = ""
    ws._last_refusal_ms = 0
    ws._started_ms = engine.utc_now_ms() - 120000
    ws._last_subscribe_ms = engine.utc_now_ms() - 120000
    ws._last_socket_error = ""
    return ws


def _new_core():
    return engine.LiveCopyCore(source_csv=engine.RAW_LEADER_FILLS_CSV)


# --------------------------------------------------------------------------- #
# HEALTH-001 — WS health visible
# --------------------------------------------------------------------------- #
def test_health_001_ws_health_publishes_per_wallet_state_staleness_and_reconnects(
    tmp_path,
):
    """HEALTH-001 invariant: WS health must expose per-wallet state, staleness and reconnects.

    The health file must carry each wallet's last message time / staleness and the
    shared reconnect count so a restart operator can see the feed's truth.
    """
    _setup_engine_paths(tmp_path)
    wallet = "0x" + "a" * 40
    payload = engine.WSManager.write_health(_fake_ws(wallet, silence_ms=5000))

    assert (
        engine.LIVE_WS_HEALTH_FILE.is_file()
    ), "HEALTH-001: WS health file was not written"
    assert wallet in payload.get(
        "wallets", {}
    ), "HEALTH-001: no per-wallet WS state published"
    row = payload["wallets"][wallet]
    for field in ("last_message_ms", "stale_ms", "stale", "last_error"):
        assert (
            field in row
        ), f"HEALTH-001: per-wallet WS state is missing {field!r}: {row}"
    summary = payload["ws_summary"]
    assert (
        summary.get("total_reconnect_count") == 4
    ), f"HEALTH-001: reconnect count not visible (got {summary.get('total_reconnect_count')!r})"
    assert summary.get("wallet_count") == 1 and summary.get(
        "ws_status"
    ), f"HEALTH-001: WS summary incomplete: {summary}"


def test_health_001_wallet_silent_beyond_subscribed_threshold_is_flagged(tmp_path, monkeypatch):
    """HEALTH-001: acknowledged-wallet silence beyond the configured threshold is stale."""
    _setup_engine_paths(tmp_path)
    monkeypatch.setenv("HL_LIVE_WS_SUBSCRIBED_STALE_MS", str(HL_LIVE_WS_SUBSCRIBED_STALE_MS))
    wallet = "0x" + "a" * 40
    silence_ms = HL_LIVE_WS_SUBSCRIBED_STALE_MS + 30000
    payload = engine.WSManager.write_health(_fake_ws(wallet, silence_ms=silence_ms))
    row, summary = payload["wallets"][wallet], payload["ws_summary"]

    assert row["stale"] is True, (
        f"HEALTH-001: wallet silent {silence_ms} ms (> subscribed threshold="
        f"{HL_LIVE_WS_SUBSCRIBED_STALE_MS}) "
        f"must be flagged stale; got stale={row['stale']} (silence_ms={row['stale_ms']}, "
        f"grade={summary.get('worst_health_grade')}, status={summary.get('ws_status')})."
    )
    assert (
        summary["stale_count"] >= 1
    ), f"HEALTH-001: stale wallet not counted (stale_count={summary['stale_count']})"
    assert (
        summary["worst_health_grade"] == "DEGRADED"
    ), f"HEALTH-001: stale wallet must degrade WS grade; got {summary['worst_health_grade']!r}"


def test_health_001_fresh_wallet_within_subscribed_threshold_is_not_flagged(tmp_path, monkeypatch):
    """HEALTH-001: an acknowledged wallet heard within its threshold is not stale."""
    _setup_engine_paths(tmp_path)
    monkeypatch.setenv("HL_LIVE_WS_SUBSCRIBED_STALE_MS", str(HL_LIVE_WS_SUBSCRIBED_STALE_MS))
    wallet = "0x" + "a" * 40
    payload = engine.WSManager.write_health(_fake_ws(wallet, silence_ms=5000))
    row, summary = payload["wallets"][wallet], payload["ws_summary"]

    assert (
        row["stale"] is False
    ), f"HEALTH-001: fresh wallet wrongly flagged stale: {row}"
    assert (
        summary["stale_count"] == 0
    ), f"HEALTH-001: stale_count should be 0, got {summary['stale_count']}"
    assert (
        summary["worst_health_grade"] == "OK"
    ), f"HEALTH-001: fresh feed should grade OK, got {summary['worst_health_grade']!r}"


# --------------------------------------------------------------------------- #
# HEALTH-002 — follower truth freshness visible
# --------------------------------------------------------------------------- #
def test_health_002_last_master_truth_age_is_visible_in_service_state(tmp_path):
    """HEALTH-002 invariant: the age of the last MASTER truth read is visible.

    After a cycle the published service state must carry ``last_copy_poll_age_ms``
    for the operator/UI, computed from the copy-poll cursor.
    """
    _setup_engine_paths(tmp_path)
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    engine.atomic_write_json(
        engine.CORE_RUNTIME_STATE_FILE,
        {
            "last_copy_poll_ms": engine.utc_now_ms() - 120000,
        },
    )
    engine.atomic_write_json(engine.COPY_POLL_STATE_FILE, {})
    core = _new_core()
    try:
        core.run_cycle(
            use_source_csv=False,
            poll_live=False,
            poll_copy=False,
            reconcile_exchange=False,
        )
        state = _wait_for_state(lambda s: "last_copy_poll_age_ms" in s)
    finally:
        core.stop()

    assert "last_copy_poll_age_ms" in state, (
        "HEALTH-002: last MASTER truth age is not visible in the service state; "
        f"keys={sorted(k for k in state if 'poll' in k or 'age' in k)}"
    )
    assert (
        state["last_copy_poll_age_ms"] >= 120000
    ), f"HEALTH-002: age should reflect the old cursor; got {state['last_copy_poll_age_ms']!r}"


def test_health_002_stale_follower_truth_blocks_sizing(tmp_path, monkeypatch):
    """Stale follower snapshot truth blocks OPEN sizing even when the copy cursor is fresh."""
    _setup_engine_paths(tmp_path)
    monkeypatch.setenv("HL_LIVE_WS_ENABLED", "0")
    monkeypatch.setenv("HL_LIVE_GATES_ALERT_ONLY", "1")
    monkeypatch.setenv("HL_LIVE_COPY_POLL_ENTRY_BLOCK_MS", "1")
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    now_ms = engine.utc_now_ms()
    engine.atomic_write_json(
        engine.CORE_RUNTIME_STATE_FILE,
        {"last_copy_poll_ms": now_ms},
    )
    engine.atomic_write_json(
        engine.COPY_POLL_STATE_FILE,
        {"last_copy_poll_ms": now_ms, "last_exchange_snapshot_refresh_ms": now_ms - 5000},
    )
    core = _new_core()
    monkeypatch.setenv("HL_LIVE_WS_ENABLED", "1")
    monkeypatch.setattr(
        core.ws,
        "write_health",
        lambda: {"ws_summary": {"worst_health_grade": "DEGRADED"}},
    )
    open_fill = engine.LeaderFill(
        "health-002-open", wallet, "BTC", "BUY", 100.0, 1.0,
        engine.utc_now_ms(), "WS_CAPTURED",
    )
    try:
        core.run_cycle(
            use_source_csv=False,
            poll_live=False,
            poll_copy=False,
            reconcile_exchange=False,
        )
        reason = core._entry_sends_blocked_reason
        open_sizing_blocked = core.intent_builder.blocked_locally(open_fill, reason)
    finally:
        core.stop()

    assert reason == "COPY_POLL_STALE", (
        f"HEALTH-002: stale MASTER truth must block sizing with COPY_POLL_STALE; got {reason!r}"
    )
    assert open_sizing_blocked is True, (
        "HEALTH-002: a no-cap ENTRY must remain locally blocked when MASTER truth is stale"
    )


def test_health_002_fresh_follower_truth_does_not_block_sizing(tmp_path, monkeypatch):
    """Fresh follower snapshot truth wins over a stale background copy cursor."""
    _setup_engine_paths(tmp_path)
    monkeypatch.setenv("HL_LIVE_WS_ENABLED", "0")
    monkeypatch.setenv("HL_LIVE_COPY_POLL_ENTRY_BLOCK_MS", str(3600000))
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    now_ms = engine.utc_now_ms()
    engine.atomic_write_json(engine.CORE_RUNTIME_STATE_FILE, {"last_copy_poll_ms": now_ms - 120000})
    _seed_fresh_truth(now_ms)
    core = _new_core()
    try:
        core.run_cycle(
            use_source_csv=False,
            poll_live=False,
            poll_copy=False,
            reconcile_exchange=False,
        )
        reason = core._entry_sends_blocked_reason
    finally:
        core.stop()

    assert (
        reason != "COPY_POLL_STALE"
    ), f"HEALTH-002: fresh truth must not raise COPY_POLL_STALE; got {reason!r}"


def test_health_002_stale_scoped_truth_blocks_entry_and_add_before_sizing_without_cap(
    tmp_path, monkeypatch
):
    """Stale scoped follower truth blocks ENTRY/ADD before sizing even with caps off."""
    _setup_engine_paths(tmp_path)
    monkeypatch.setenv("HL_LIVE_WS_ENABLED", "0")
    monkeypatch.setenv("HL_LIVE_COPY_POLL_ENTRY_BLOCK_MS", "1")
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    engine.atomic_write_json(
        engine.CORE_RUNTIME_STATE_FILE,
        {"last_copy_poll_ms": engine.utc_now_ms()},
    )
    now_ms = engine.utc_now_ms()
    engine.atomic_write_json(
        engine.COPY_POLL_STATE_FILE,
        {"last_copy_poll_ms": now_ms, "last_exchange_snapshot_refresh_ms": now_ms - 5000},
    )
    core = _new_core()
    sizing_calls = []
    monkeypatch.setattr(core.intent_builder, "_order_value_px", lambda fill: fill.price)
    original_copy_notional = core.intent_builder._copy_notional

    def count_sizing(*args, **kwargs):
        sizing_calls.append(1)
        return original_copy_notional(*args, **kwargs)

    monkeypatch.setattr(core.intent_builder, "_copy_notional", count_sizing)
    try:
        core.run_cycle(
            use_source_csv=False,
            poll_live=False,
            poll_copy=False,
            reconcile_exchange=False,
        )
        reason = core._entry_sends_blocked_reason
        monkeypatch.setattr(core.intent_builder.cfg, "is_symbol_allowed", lambda coin: (True, ""))
        monkeypatch.setattr(core.intent_builder.cfg, "liquidity_block", lambda coin: (True, ""))
        intents = []
        for cap in ("missing", "disabled"):
            if cap == "missing":
                core.intent_builder.cfg.global_controls.pop("max_order_notional_usd", None)
            else:
                core.intent_builder.cfg.global_controls["max_order_notional_usd"] = 0
            for lifecycle in ("ENTRY", "ADD"):
                if lifecycle == "ADD":
                    core.intent_builder.ledger.sleeve(wallet, "BTC")["signed_size"] = 0.5
                fill = engine.LeaderFill(
                    f"health-002-stale-before-sizing-{cap}-{lifecycle.lower()}", wallet, "BTC", "BUY", 100.0, 1.0,
                    engine.utc_now_ms(), "WS_CAPTURED",
                )
                _, _, intent = core._process_leader_fill(fill, entry_block_reason=reason)
                intents.append(intent)
    finally:
        core.stop()

    assert reason == "COPY_POLL_STALE", reason
    assert all(intent.decision == "SEND_BLOCKED_RISK" for intent in intents), [
        intent.decision for intent in intents
    ]
    assert all("stale" in intent.reason.lower() for intent in intents), [
        intent.reason for intent in intents
    ]
    assert sizing_calls == [], "stale scoped truth must be checked before copy sizing"


def test_health_002_missing_scoped_truth_fails_closed(tmp_path, monkeypatch):
    _setup_engine_paths(tmp_path)
    monkeypatch.setenv("HL_LIVE_WS_ENABLED", "0")
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    now_ms = engine.utc_now_ms()
    engine.atomic_write_json(engine.CORE_RUNTIME_STATE_FILE, {"last_copy_poll_ms": now_ms})
    engine.atomic_write_json(engine.COPY_POLL_STATE_FILE, {"last_copy_poll_ms": now_ms})
    core = _new_core()
    try:
        core.run_cycle(
            use_source_csv=False,
            poll_live=False,
            poll_copy=False,
            reconcile_exchange=False,
        )
        reason = core._entry_sends_blocked_reason
    finally:
        core.stop()

    assert reason == "COPY_POLL_STALE", (
        f"HEALTH-002: missing scoped follower truth must fail closed; got {reason!r}"
    )


def test_health_002_stale_truth_does_not_block_reduce_or_exit(tmp_path):
    _setup_engine_paths(tmp_path)
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    core = _new_core()
    core.intent_builder.ledger.sleeve(wallet, "BTC")["signed_size"] = 1.0
    try:
        reduced = core.intent_builder.build(
            engine.LeaderFill(
                "health-002-stale-reduce", wallet, "BTC", "SELL", 100.0, 0.25,
                engine.utc_now_ms(), "WS_CAPTURED", raw={"startPosition": 1.0},
            ),
            "COPY_POLL_STALE",
        )
        exited = core.intent_builder.build(
            engine.LeaderFill(
                "health-002-stale-exit", wallet, "BTC", "SELL", 100.0, 1.0,
                engine.utc_now_ms(), "WS_CAPTURED", raw={"startPosition": 1.0},
            ),
            "COPY_POLL_STALE",
        )
    finally:
        core.stop()

    assert reduced.decision == "EXIT_ALLOWED", reduced.decision
    assert exited.decision == "EXIT_ALLOWED", exited.decision


def test_health_005_incomplete_snapshot_does_not_stamp_follower_truth_fresh(
    tmp_path, monkeypatch
):
    _setup_engine_paths(tmp_path)
    monkeypatch.setenv("HL_LIVE_SNAPSHOT_REFRESH_INTERVAL_SEC", "0")
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    old_refresh_ms = engine.utc_now_ms() - 60000
    engine.atomic_write_json(
        engine.COPY_POLL_STATE_FILE,
        {"last_copy_poll_ms": old_refresh_ms, "last_exchange_snapshot_refresh_ms": old_refresh_ms},
    )
    core = _new_core()
    core.copy_ingestor.poll_copy_account_fills = lambda *args, **kwargs: ([], "COPY_ACCOUNT_POLLED")
    core.reconciler.fetch_snapshot = lambda: (
        {
            "positions_by_coin": {},
            "xyz_read_ok": False,
            "spot_usdc_read_ok": False,
            "account_mode": "unknown",
        },
        "SNAPSHOT_OK",
    )
    core.reconciler.audit_orphan_attribution = lambda _snapshot: None
    try:
        core.copy_poll_once()
        copy_state = engine.load_json(engine.COPY_POLL_STATE_FILE, {})
    finally:
        core.stop()

    assert copy_state["last_exchange_snapshot_refresh_ms"] == old_refresh_ms


def test_health_005_unrecognised_entry_hold_does_not_consume_fill(tmp_path):
    _setup_engine_paths(tmp_path)
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    core = _new_core()
    fill = engine.LeaderFill(
        "health-005-unrecognised-hold", wallet, "BTC", "BUY", 100.0, 1.0,
        engine.utc_now_ms(), "WS_CAPTURED",
    )
    intent = replace(
        core.intent_builder.build(fill),
        decision="SEND_BLOCKED_RISK",
        reason="UNRECOGNISED_HOLD: follower truth pending",
    )
    second_fill = replace(fill, leader_fill_id="health-005-other-leader", leader_wallet="0x" + "b" * 40)
    second_intent = replace(intent, fill=second_fill)
    try:
        deferred = core._defer_unreadable_truth(fill, intent, [fill.leader_fill_id])
        other_deferred = core._defer_unreadable_truth(
            second_fill, second_intent, [second_fill.leader_fill_id]
        )
        held = {core._guard_key(fill), core._guard_key(second_fill)} <= set(core._deferred)
    finally:
        core.stop()

    assert deferred is True
    assert other_deferred is True
    assert held is True


def test_health_006_stale_truth_hold_is_replayable_not_consumed(tmp_path):
    """A stale-truth ENTRY block (COPY_POLL_STALE) is a held fill, replayed once truth is fresh; never dropped."""
    _setup_engine_paths(tmp_path)
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    core = _new_core()
    fill = engine.LeaderFill(
        "health-006-stale-hold", wallet, "BTC", "BUY", 100.0, 1.0,
        engine.utc_now_ms(), "WS_CAPTURED",
    )
    intent = core.intent_builder.build(fill, "COPY_POLL_STALE")
    try:
        deferred = core._defer_unreadable_truth(fill, intent, [fill.leader_fill_id])
        held = core._guard_key(fill) in core._deferred
    finally:
        core.stop()

    assert intent.decision == "SEND_BLOCKED_RISK", intent.decision
    assert deferred is True, "stale-truth ENTRY block must be held for replay, not consumed"
    assert held is True


def test_health_007_stale_truth_checked_at_each_entry_sizing_decision(tmp_path, monkeypatch):
    """The stale check runs per ENTRY sizing decision against the validated snapshot stamp, not only once per cycle:
    a cycle that started fresh must not size an ENTRY after the stamp has gone stale."""
    _setup_engine_paths(tmp_path)
    monkeypatch.setenv("HL_LIVE_COPY_POLL_ENTRY_BLOCK_MS", "1000")
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    engine.atomic_write_json(
        engine.COPY_POLL_STATE_FILE,
        {"last_copy_poll_ms": engine.utc_now_ms(), "last_exchange_snapshot_refresh_ms": engine.utc_now_ms() - 60000},
    )
    core = _new_core()
    sizing_calls = []
    original_copy_notional = core.intent_builder._copy_notional

    def count_sizing(*args, **kwargs):
        sizing_calls.append(1)
        return original_copy_notional(*args, **kwargs)

    monkeypatch.setattr(core.intent_builder, "_copy_notional", count_sizing)
    monkeypatch.setattr(core.intent_builder, "_order_value_px", lambda fill: fill.price)
    monkeypatch.setattr(core.intent_builder.cfg, "is_symbol_allowed", lambda coin: (True, ""))
    monkeypatch.setattr(core.intent_builder.cfg, "liquidity_block", lambda coin: (True, ""))
    fill = engine.LeaderFill(
        "health-007-stale-sizing", wallet, "BTC", "BUY", 100.0, 1.0,
        engine.utc_now_ms(), "WS_CAPTURED",
    )
    try:
        intent = core.intent_builder.build(fill, "")  # cycle gate passed: no reason carried in
    finally:
        core.stop()

    assert intent.decision == "SEND_BLOCKED_RISK", intent.decision
    assert "COPY_POLL_STALE" in intent.reason, intent.reason
    assert sizing_calls == [], "stale validated stamp must block before copy sizing"


def test_health_008_stale_truth_hold_past_limit_is_retried_not_terminal(tmp_path, monkeypatch):
    """A stale-truth hold still undecided past the limit stays held and is alerted; it is never a terminal block."""
    _setup_engine_paths(tmp_path)
    monkeypatch.setenv("HL_LIVE_DEFER_MAX_SEC", "1")
    monkeypatch.setenv("HL_LIVE_DEFER_ALERT_SEC", "1")
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    core = _new_core()
    fill = engine.LeaderFill(
        "health-008-past-limit", wallet, "BTC", "BUY", 100.0, 1.0,
        engine.utc_now_ms(), "WS_CAPTURED",
    )
    intent = core.intent_builder.build(fill, "COPY_POLL_STALE")
    try:
        key = core._guard_key(fill)
        core.__dict__.setdefault("_defer_first_ms", {})[key] = engine.utc_now_ms() - 60000
        deferred = core._defer_unreadable_truth(fill, intent, [fill.leader_fill_id])
        core._alert_held_past_limit()
        still_held = key in core._deferred
        alerted = key in core.__dict__.get("_defer_alerted", set())
    finally:
        core.stop()

    assert deferred is True, "past-limit stale-truth hold must not fall through to a terminal block"
    assert still_held is True, "past-limit hold must keep being retried"
    assert alerted is True, "past-limit hold must raise a visible alert"


def test_health_009_stamp_falls_back_to_core_state_like_cycle_gate(tmp_path, monkeypatch):
    """Per-decision stamp uses the cycle gate's source: copy poll stamp, else core runtime state. Missing both fails closed."""
    _setup_engine_paths(tmp_path)
    monkeypatch.setenv("HL_LIVE_COPY_POLL_ENTRY_BLOCK_MS", "300000")
    now_ms = engine.utc_now_ms()
    engine.atomic_write_json(engine.COPY_POLL_STATE_FILE, {"last_copy_poll_ms": now_ms})
    engine.atomic_write_json(engine.CORE_RUNTIME_STATE_FILE, {"last_exchange_snapshot_refresh_ms": now_ms})
    engine.atomic_write_json(engine.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"snapshot_id": "snap-core"})
    engine.atomic_write_json(engine.COPY_POLL_STATE_FILE, {"last_copy_poll_ms": now_ms, "last_exchange_snapshot_id": "snap-core"})
    fresh_via_core = engine._validated_truth_stale_reason()
    engine.atomic_write_json(engine.COPY_POLL_STATE_FILE, {"last_copy_poll_ms": now_ms})
    engine.atomic_write_json(engine.CORE_RUNTIME_STATE_FILE, {"last_copy_poll_ms": now_ms})
    missing_both = engine._validated_truth_stale_reason()

    assert fresh_via_core == "", f"core-state fallback must count as fresh truth; got {fresh_via_core!r}"
    assert missing_both == "COPY_POLL_STALE", f"missing stamp must fail closed; got {missing_both!r}"


def test_health_010_stamp_is_void_once_its_snapshot_is_replaced(tmp_path):
    """The freshness stamp validates one snapshot only: replacing the snapshot file (a later read, complete or not)
    voids the stamp, so ENTRY/ADD sizing fails closed until a complete read stamps the new snapshot."""
    _setup_engine_paths(tmp_path)
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    now_ms = engine.utc_now_ms()
    engine.atomic_write_json(engine.COPY_POLL_STATE_FILE, {
        "last_copy_poll_ms": now_ms, "last_exchange_snapshot_refresh_ms": now_ms, "last_exchange_snapshot_id": "snap-A",
    })
    engine.atomic_write_json(engine.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"snapshot_id": "snap-A"})
    matching = engine._validated_truth_stale_reason()
    engine.atomic_write_json(engine.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {
        "snapshot_id": "snap-B", "created_at_ms": now_ms, "xyz_read_ok": False,
    })
    replaced = engine._validated_truth_stale_reason()

    assert matching == "", f"stamp of the file it validates must count as fresh; got {matching!r}"
    assert replaced == "COPY_POLL_STALE", f"replaced snapshot must void the stamp; got {replaced!r}"


def test_health_010b_complete_read_records_the_snapshot_identity(tmp_path, monkeypatch):
    _setup_engine_paths(tmp_path)
    monkeypatch.setenv("HL_LIVE_SNAPSHOT_REFRESH_INTERVAL_SEC", "0")
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    engine.atomic_write_json(engine.COPY_POLL_STATE_FILE, {"last_copy_poll_ms": 0, "last_exchange_snapshot_refresh_ms": 0})
    core = _new_core()
    core.copy_ingestor.poll_copy_account_fills = lambda *args, **kwargs: ([], "COPY_ACCOUNT_POLLED")
    core.reconciler.fetch_snapshot = lambda: (
        {"snapshot_id": "snap-C", "raw": {"assetPositions": []}, "positions_by_coin": {},
         "xyz_read_ok": True, "spot_usdc_read_ok": True,
         "account_mode": "standard"},
        "SNAPSHOT_OK",
    )
    core.reconciler.audit_orphan_attribution = lambda _snapshot: None
    try:
        core.copy_poll_once()
        copy_state = engine.load_json(engine.COPY_POLL_STATE_FILE, {})
    finally:
        core.stop()

    assert copy_state.get("last_exchange_snapshot_id") == "snap-C", copy_state


def test_health_011_replay_releases_a_hold_only_after_successful_dispatch(tmp_path):
    _setup_engine_paths(tmp_path)
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    core = _new_core()
    fill = engine.LeaderFill("health-011-replay", wallet, "BTC", "BUY", 100.0, 1.0,
                             engine.utc_now_ms(), "WS_CAPTURED")
    intent = core.intent_builder.build(fill, "COPY_POLL_STALE")
    key = core._guard_key(fill)
    try:
        core._defer_unreadable_truth(fill, intent, [fill.leader_fill_id])
        core._dispatch_fill = lambda _f: False  # queue refused: the fill was not offered again
        core._replay_due_held(now=float("inf"))
        still_held = key in core._deferred
        core._dispatch_fill = lambda _f: True  # offered again: the hold may go
        core._replay_due_held(now=float("inf"))
        released = key not in core._deferred
    finally:
        core.stop()

    assert still_held, "a refused dispatch must keep the fill held"
    assert released, "a successful dispatch must release the hold"


def test_health_013_missing_stamp_blocks_entry_but_never_a_close(tmp_path, monkeypatch):
    """No copy-poll stamp and no core stamp at all: ENTRY/ADD is blocked as COPY_POLL_STALE before sizing; a reduce or
    exit is still allowed (closes are never blocked by truth)."""
    _setup_engine_paths(tmp_path)
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    for f in (engine.COPY_POLL_STATE_FILE, engine.CORE_RUNTIME_STATE_FILE, engine.EXCHANGE_ACCOUNT_SNAPSHOT_FILE):
        if f.exists():
            f.unlink()
    core = _new_core()
    core.intent_builder.ledger.sleeve(wallet, "BTC")["signed_size"] = 1.0
    monkeypatch.setattr(core.intent_builder, "_order_value_px", lambda fill: fill.price)
    monkeypatch.setattr(core.intent_builder.cfg, "is_symbol_allowed", lambda coin: (True, ""))
    monkeypatch.setattr(core.intent_builder.cfg, "liquidity_block", lambda coin: (True, ""))
    try:
        entry = core.intent_builder.build(engine.LeaderFill(
            "health-013-entry", wallet, "ETH", "BUY", 100.0, 1.0, engine.utc_now_ms(), "WS_CAPTURED"), "")
        exit_ = core.intent_builder.build(engine.LeaderFill(
            "health-013-exit", wallet, "BTC", "SELL", 100.0, 1.0, engine.utc_now_ms(), "WS_CAPTURED",
            raw={"startPosition": 1.0}), "")
    finally:
        core.stop()

    assert entry.decision == "SEND_BLOCKED_RISK", entry.decision
    assert entry.reason == "COPY_POLL_STALE", entry.reason
    assert exit_.decision == "EXIT_ALLOWED", exit_.decision

def test_health_012_stale_opening_leg_does_not_suppress_flip_close(tmp_path):
    """Closes are sacred: a stale-truth opening leg of a flip holds only that leg; its close leg is sized and recorded."""
    _setup_engine_paths(tmp_path)
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    core = _new_core()
    core.intent_builder.ledger.sleeve(wallet, "BTC")["signed_size"] = 1.0
    fill = engine.LeaderFill("health-012-flip", wallet, "BTC", "SELL", 100.0, 3.0,
                             engine.utc_now_ms(), "WS_CAPTURED", raw={"startPosition": 1.0})
    try:
        _ok, why, _intent = core._process_leader_fill(fill, entry_block_reason="COPY_POLL_STALE")
        close_recorded = any(i.fill.leader_fill_id.endswith(":close") for i in core.intents_by_id.values())
        held_entries = core.__dict__.get("_held_entries", {}) or {}
        open_held = (any(":open" in str(k) for k in core._deferred)
                     or any(str(i.fill.leader_fill_id).endswith(":open") for (_f, i, _r) in held_entries.values()))
    finally:
        core.stop()

    assert why != "REPLAY_DEFERRED_TRUTH_UNREADABLE", "the whole flip must not be held behind its opening leg"
    assert close_recorded, "the close leg must be recorded and sent independently of the stale opening leg"
    assert open_held, "the stale opening leg itself must stay held for replay"


# --------------------------------------------------------------------------- #
# HEALTH-004 — local failure isolation
# --------------------------------------------------------------------------- #
def test_health_004_one_bad_wallet_api_response_blocks_only_that_key(
    tmp_path, monkeypatch
):
    """HEALTH-004 invariant: one bad wallet/API response blocks only that key
    (LOCAL_FAILURES_PROMOTED_TO_GLOBAL_OFF = 0; only the five account-wide
    hazards G1-G5 may stop the whole account).

    Wallet A's leader poll fails while wallet B's succeeds: the failure is visible
    as a network error, but it must not become a global entry stop and B must stay
    locally sendable.
    """
    _setup_engine_paths(tmp_path)
    monkeypatch.setenv("HL_LIVE_WS_ENABLED", "0")
    wallet_a = "0x" + "a" * 40
    wallet_b = "0x" + "b" * 40
    _write_config([wallet_a, wallet_b])
    engine.atomic_write_json(engine.CORE_RUNTIME_STATE_FILE, {})
    _seed_fresh_truth(engine.utc_now_ms())

    class _Ingestor:
        def poll_hyperliquid_fills(self, wallet, start_ms, end_ms=None):
            return [], ("POLL_FAILED" if wallet == wallet_a else "POLL_OK")

    core = _new_core()
    core.ingestor = _Ingestor()
    try:
        summary = core.run_cycle(
            use_source_csv=False,
            poll_live=True,
            poll_copy=False,
            reconcile_exchange=False,
        )
        fill_b = engine.LeaderFill(
            "t-b",
            wallet_b,
            "BTC",
            "BUY",
            100.0,
            1.0,
            engine.utc_now_ms(),
            "WS_CAPTURED",
        )
        b_blocked = core.intent_builder.blocked_locally(fill_b)
        global_reason = core._entry_sends_blocked_reason
    finally:
        core.stop()

    assert (
        summary.network_errors >= 1
    ), "HEALTH-004: the bad wallet's poll failure should be observed as a network error"
    assert global_reason == "", (
        f"HEALTH-004: one wallet's API failure was promoted to a global stop "
        f"({global_reason!r}); LOCAL_FAILURES_PROMOTED_TO_GLOBAL_OFF must stay 0 "
        f"(account-wide hazards are only {sorted(ACCOUNT_WIDE_HAZARDS)})"
    )
    assert (
        b_blocked is False
    ), "HEALTH-004: a failure on wallet A must not make healthy wallet B's entry locally blocked"


def test_health_004_one_bad_symbol_blocks_only_that_key(tmp_path, monkeypatch):
    """HEALTH-004 invariant: one bad symbol blocks only that key, never other symbols."""
    _setup_engine_paths(tmp_path)
    monkeypatch.setenv("HL_LIVE_WS_ENABLED", "0")
    wallet = "0x" + "a" * 40
    _write_config([wallet], blocklist=["ETH"])
    engine.atomic_write_json(engine.CORE_RUNTIME_STATE_FILE, {})
    core = _new_core()
    try:
        now = engine.utc_now_ms()
        eth = engine.LeaderFill(
            "t-eth", wallet, "ETH", "BUY", 100.0, 1.0, now, "WS_CAPTURED"
        )
        btc = engine.LeaderFill(
            "t-btc", wallet, "BTC", "BUY", 100.0, 1.0, now, "WS_CAPTURED"
        )
        eth_blocked = core.intent_builder.blocked_locally(eth)
        btc_blocked = core.intent_builder.blocked_locally(btc)
    finally:
        core.stop()

    assert (
        eth_blocked is True
    ), "HEALTH-004: blocklisted symbol ETH should be blocked locally"
    assert (
        btc_blocked is False
    ), "HEALTH-004: blocking ETH must not block BTC (local isolation)"


def test_health_004_operator_off_is_account_wide_but_local_failure_is_not(
    tmp_path, monkeypatch
):
    """HEALTH-004 invariant: operator mode OFF (hazard G4) is account-wide; a local
    key failure is not.

    G4 is one of the five account-wide hazards, so master sending off surfaces as a
    global send block. That is the allowed global surface; a per-wallet failure must
    not join it (checked by the sibling tests above).
    """
    _setup_engine_paths(tmp_path)
    monkeypatch.setenv("HL_LIVE_WS_ENABLED", "0")
    wallet = "0x" + "a" * 40
    _write_config([wallet], auto_send=False)
    engine.atomic_write_json(engine.CORE_RUNTIME_STATE_FILE, {})
    core = _new_core()
    try:
        reason = core.cfg.send_block_reason
    finally:
        core.stop()

    assert (
        reason == "MASTER_REAL_ORDERS_OFF"
    ), f"HEALTH-004: operator mode OFF (G4) must be the account-wide send block; got {reason!r}"
