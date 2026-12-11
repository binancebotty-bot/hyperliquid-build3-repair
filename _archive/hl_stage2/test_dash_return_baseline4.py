"""Baseline4 regressions for claim ownership and leader poll cursor durability.

Offline only: the exchange readers and sender remain disabled/stubbed.
Run with ``python -u test_dash_return_baseline4.py``.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import traceback
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
LANE_TMP = Path(tempfile.mkdtemp(prefix="dash_baseline4_"))
CFG_DIR = LANE_TMP / "cfg"
CFG_DIR.mkdir(parents=True, exist_ok=True)
CFG_FILE = CFG_DIR / "baseline6.json"
CFG_FILE.write_text("{}", encoding="utf-8")
os.environ.update({
    "HL_LIVE_CONFIG_FILE": str(CFG_FILE),
    "HL_LIVE_ENV_FILE": str(CFG_DIR / "baseline6-missing.env"),
    "HL_LIVE_AUDIT_DIR": str(LANE_TMP / "baseline6-script-audit"),
    "HL_LIVE_WS_ENABLED": "0",
    "HL_LIVE_AUTO_SEND_ENABLED": "0",
    "HL_LIVE_LIQ_PARITY": "0",
    "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_PREWARM_SYMBOL_META": "0",
    "HL_LIVE_PREWARM_SDK_CLIENT": "0",
    "HL_LIVE_LEADER_POLL_INTERVAL_SEC": "0",
    "HL_LIVE_DISABLE_NETWORK_REFRESH": "1",
    "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet",
})

import HL_Live_Copy_Service_Core as c  # noqa: E402

assert c.LEADER_NETWORK == "testnet" and c.FOLLOWER_NETWORK == "testnet"

LEADER = "0x" + "a" * 40
FOLLOWER = "0x" + "c" * 40
RESULTS: list[tuple[str, bool, str]] = []


def test_failed_claimant_preserves_sibling_token() -> None:
    copy_id = "sibling-token"
    c.AUDIT_DIR = Path(tempfile.mkdtemp(prefix="baseline4_claim_", dir=LANE_TMP))
    with c._INFLIGHT_CLAIMS_LOCK:
        c._INFLIGHT_CLAIMS.discard(copy_id)
        c._INFLIGHT_CLAIM_TOKENS.pop(copy_id, None)
    assert c.claim_copy_fill_process_marker(copy_id)
    with c._INFLIGHT_CLAIMS_LOCK:
        token = c._INFLIGHT_CLAIM_TOKENS[copy_id]

    matcher = object.__new__(c.CopyFillMatcher)
    matcher.copy_fill_id = lambda _raw: copy_id
    matcher._match_and_apply = lambda *_args: (_ for _ in ()).throw(c.CopyFillClaimRetry(copy_id))
    matcher.on_retry = lambda _copy_id: None
    errors: list[BaseException] = []

    def failed_claimant() -> None:
        try:
            matcher.match_and_apply({"id": copy_id}, {})
        except BaseException as exc:  # captured so the owner thread can assert below
            errors.append(exc)

    other = threading.Thread(target=failed_claimant)
    other.start()
    other.join(timeout=5)
    assert not other.is_alive()
    assert not errors
    with c._INFLIGHT_CLAIMS_LOCK:
        assert copy_id in c._INFLIGHT_CLAIMS, "failed claimant removed the live sibling's inflight marker"
        assert c._INFLIGHT_CLAIM_TOKENS.get(copy_id) == token, "failed claimant erased the live sibling's token"
    c.commit_copy_fill_process_marker(copy_id, token)


def _cycle_cursor(*, label: str, poll_status: str, poll_fills: list, ws_fills: list) -> tuple[int, int]:
    root = Path(tempfile.mkdtemp(prefix=f"baseline4_{label}_", dir=LANE_TMP))
    c.AUDIT_DIR = root / "audit"
    c.APPEND_ONLY_DIR = c.AUDIT_DIR / "append_only"
    c.CORE_RUNTIME_STATE_FILE = c.AUDIT_DIR / "clean_core_runtime_state.json"
    c.COPY_POLL_STATE_FILE = c.AUDIT_DIR / "copy_poll_state.json"
    c.LIVE_CONFIG_FILE = CFG_FILE
    c.ensure_dirs()
    now = c.utc_now_ms()
    fill_ms = now - 2 * 60 * 60 * 1000
    fill = c.LeaderFill(f"{label}-fill", LEADER, "BTC", "BUY", 100.0, 0.01, fill_ms,
                        "POLL" if poll_fills else "WS_CAPTURED", 0, {"dir": "Open Long"})
    c.USER_WALLET = FOLLOWER
    c.atomic_write_json(CFG_FILE, {
        "auto_send_enabled": False,
        "global_controls": {"min_notional": 1, "max_order_notional_usd": 100000},
        "wallets": {LEADER: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 10}},
    })
    c.atomic_write_json(c.CORE_RUNTIME_STATE_FILE, {
        "live_start_ms": 1,
        "last_leader_poll_cursor_ms": {LEADER: fill_ms - 1},
    })
    c.MIDS_FETCHER = lambda payload: [] if payload.get("type") == "perpDexs" else {"BTC": "100"}
    c.EXPOSURE_FETCHER = lambda payload: [] if payload.get("type") == "perpDexs" else {
        "assetPositions": [], "marginSummary": {"accountValue": "100000"}}
    core = c.LiveCopyCore(source_csv=root / "none.csv")
    core.sender.refresh_asset_universe = lambda: None
    core.sender._pre_send_ownership_gate = lambda _intent: (True, {})
    core.async_dispatch = True
    core._hot_stop_event.set()
    for worker in core._hot_threads:
        worker.join(timeout=2)
    core._hot_stop_event.clear()
    core._last_leader_poll_ms = 0
    core._daily_loss_block = lambda: ""
    core._scope_sweep_block = lambda: ""
    core._builder_dex_list_block = lambda: ""
    core.poll_wallets = lambda: [LEADER]
    core.ws.drain = lambda: list(ws_fills)
    core.ws.write_health = lambda: {"ws_summary": {"worst_health_grade": "OK"}}
    core.ingestor.poll_hyperliquid_fills = lambda *_args: ([fill] if poll_fills else [], poll_status)
    try:
        summary = core.run_cycle(use_source_csv=False, poll_live=True)
        state = c.load_json(c.CORE_RUNTIME_STATE_FILE, {})
        saved = int((state.get("last_leader_poll_cursor_ms") or {}).get(LEADER, 0))
        assert summary.fatal_errors == 0, f"cycle errors: {summary.fatal_errors}"
        return saved, fill_ms
    finally:
        core._hot_stop_event.set()
        core.ws.stop()
        for worker in core._hot_threads:
            worker.join(timeout=2)


def test_saved_cursor_is_bounded_by_new_poll_fill() -> None:
    saved, fill_ms = _cycle_cursor(label="save", poll_status="POLL_OK", poll_fills=[{"unused": 1}], ws_fills=[])
    assert saved <= fill_ms, f"saved poll cursor {saved} passed unhandled fill {fill_ms}"


def test_saved_cursor_is_bounded_by_websocket_fill() -> None:
    now = c.utc_now_ms()
    ws_fill = c.LeaderFill("ws-gap-fill", LEADER, "BTC", "BUY", 100.0, 0.01, now - 2 * 60 * 60 * 1000,
                           "WS_CAPTURED", 0, {"dir": "Open Long"})
    saved, fill_ms = _cycle_cursor(label="ws", poll_status="POLL_OK", poll_fills=[], ws_fills=[ws_fill])
    assert saved <= fill_ms, f"saved poll cursor {saved} passed websocket fill {fill_ms}"


def test_partial_poll_cursor_is_bounded_by_unhandled_fill() -> None:
    saved, fill_ms = _cycle_cursor(label="partial", poll_status="POLL_PARTIAL",
                                   poll_fills=[{"unused": 1}], ws_fills=[])
    assert saved <= fill_ms, f"partial poll cursor {saved} passed unhandled fill {fill_ms}"


def _run(name, fn) -> None:
    try:
        fn()
        RESULTS.append((name, True, ""))
        print(f"RESULT::{name}_PASS")
    except Exception as exc:
        RESULTS.append((name, False, f"{type(exc).__name__}: {exc}"))
        print(f"RESULT::{name}_FAIL | {type(exc).__name__}: {exc}")
        traceback.print_exc()


def main() -> None:
    _run("FAILED_CLAIMANT_PRESERVES_SIBLING_TOKEN", test_failed_claimant_preserves_sibling_token)
    _run("SAVE_CURSOR_HOLDS_NEW_POLL_FILL", test_saved_cursor_is_bounded_by_new_poll_fill)
    _run("WS_CURSOR_HOLDS_CAPTURED_FILL", test_saved_cursor_is_bounded_by_websocket_fill)
    _run("PARTIAL_CURSOR_HOLDS_UNHANDLED_FILL", test_partial_poll_cursor_is_bounded_by_unhandled_fill)
    failed = [name for name, ok, _detail in RESULTS if not ok]
    print(f"TOTAL={len(RESULTS)} PASSED={len(RESULTS) - len(failed)} FAILED={len(failed)}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
