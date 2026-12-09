#!/usr/bin/env python3
"""Red-first invariant tests for the RESTART-CRITICAL ``gap-health`` batch.

Batch: ``gap-health`` (docs/final-run-plan-20261209 GAP_BATCHES.csv).

Rows covered, with the invariant each test names in its docstring:

* HEALTH-001  WS health visible.
  Invariant: per-wallet WS state, staleness and reconnects are visible, and a
  wallet silent longer than ``HL_LIVE_WS_STALE_MS`` (30000 ms) is flagged.
  Invariant source: legacy ``HL_Live_Copy_Service.py LIVE_WS_STALE_MS`` /
  FAILURES EXC-009.

* HEALTH-002  Follower truth freshness visible.
  Invariant: the age of the last MASTER truth read is visible, and stale truth
  blocks sizing.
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

HL_LIVE_WS_STALE_MS = (
    30000  # legacy LIVE_WS_STALE_MS, the HEALTH-001 invariant threshold
)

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


def test_health_001_wallet_silent_beyond_hl_live_ws_stale_ms_is_flagged(tmp_path):
    """HEALTH-001 invariant: a wallet silent > HL_LIVE_WS_STALE_MS (30000 ms) is flagged stale.

    Red-first: the current Core tracks per-wallet silence for information only and
    leaves an acked wallet un-flagged until HL_LIVE_WS_SUBSCRIBED_STALE_MS (default
    4 h), so a 60 s silence is currently reported stale=False / WS_OK.
    """
    _setup_engine_paths(tmp_path)
    wallet = "0x" + "a" * 40
    silence_ms = 5 * HL_LIVE_WS_STALE_MS  # 60 s, comfortably beyond the 30 s invariant
    payload = engine.WSManager.write_health(_fake_ws(wallet, silence_ms=silence_ms))
    row, summary = payload["wallets"][wallet], payload["ws_summary"]

    assert row["stale"] is True, (
        f"HEALTH-001: wallet silent {silence_ms} ms (> HL_LIVE_WS_STALE_MS={HL_LIVE_WS_STALE_MS}) "
        f"must be flagged stale; got stale={row['stale']} (silence_ms={row['stale_ms']}, "
        f"grade={summary.get('worst_health_grade')}, status={summary.get('ws_status')}). "
        f"Core uses HL_LIVE_WS_SUBSCRIBED_STALE_MS (default 4 h) for acked wallets."
    )
    assert (
        summary["stale_count"] >= 1
    ), f"HEALTH-001: stale wallet not counted (stale_count={summary['stale_count']})"
    assert (
        summary["worst_health_grade"] == "DEGRADED"
    ), f"HEALTH-001: stale wallet must degrade WS grade; got {summary['worst_health_grade']!r}"


def test_health_001_fresh_wallet_within_hl_live_ws_stale_ms_is_not_flagged(tmp_path):
    """HEALTH-001 invariant (negative): a wallet heard within 30000 ms is not flagged stale."""
    _setup_engine_paths(tmp_path)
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
    """HEALTH-002 invariant: stale MASTER truth blocks sizing.

    Red-first: the cycle detects COPY_POLL_STALE but the default
    HL_LIVE_GATES_ALERT_ONLY=1 downgrades it to a GATE_WOULD_BLOCK alert, so the
    entry block reason is cleared and sizing is not actually blocked.
    """
    _setup_engine_paths(tmp_path)
    monkeypatch.setenv("HL_LIVE_WS_ENABLED", "0")
    monkeypatch.setenv("HL_LIVE_COPY_POLL_ENTRY_BLOCK_MS", "1")
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    engine.atomic_write_json(
        engine.CORE_RUNTIME_STATE_FILE,
        {
            "last_copy_poll_ms": engine.utc_now_ms() - 5000,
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
        reason = core._entry_sends_blocked_reason
        alerts = [
            r.get("status")
            for r in engine.read_csv_rows(engine.RECONCILIATION_CSV)
            if r.get("event") == "GATE_WOULD_BLOCK"
        ]
    finally:
        core.stop()

    assert reason == "COPY_POLL_STALE", (
        f"HEALTH-002: stale MASTER truth must block sizing with COPY_POLL_STALE; got {reason!r}. "
        f"Engine detected it (GATE_WOULD_BLOCK statuses={alerts}) but treats cycle gates as "
        f"alert-only (HL_LIVE_GATES_ALERT_ONLY default=1), so entries proceed."
    )


def test_health_002_fresh_follower_truth_does_not_block_sizing(tmp_path, monkeypatch):
    """HEALTH-002 invariant (negative): fresh MASTER truth does not block sizing."""
    _setup_engine_paths(tmp_path)
    monkeypatch.setenv("HL_LIVE_WS_ENABLED", "0")
    monkeypatch.setenv("HL_LIVE_COPY_POLL_ENTRY_BLOCK_MS", str(3600000))
    wallet = "0x" + "a" * 40
    _write_config([wallet])
    engine.atomic_write_json(
        engine.CORE_RUNTIME_STATE_FILE,
        {
            "last_copy_poll_ms": engine.utc_now_ms(),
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
        reason = core._entry_sends_blocked_reason
    finally:
        core.stop()

    assert (
        reason != "COPY_POLL_STALE"
    ), f"HEALTH-002: fresh truth must not raise COPY_POLL_STALE; got {reason!r}"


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
    engine.atomic_write_json(engine.COPY_POLL_STATE_FILE, {})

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
