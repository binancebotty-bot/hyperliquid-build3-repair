"""R06 red-first pytest: pristine zero start, authorized zero marker, and any-age replay.

Caller-level: drives LiveCopyCore construction and run_cycle over an in-memory userFillsByTime
window, offline, headless. No Core edits.

Spec (decided by the coordinator for R06):
  Z1 no ZERO_AUTH.json marker + no runtime state  -> fail loud at construction.
  Z2 fresh marker {generation_id, written_at_ms, procedure:'zero-restart'} + no state -> pristine
     seed at now; the marker is consumed (removed) once used.
  Z3 no marker + runtime state exists             -> recovery replay; live_start is not reset.
  Z4 corrupt marker                               -> fatal at construction.
  Z5 corrupt runtime state                        -> fatal at construction (never silent pristine).
  A2 cleared durable cursor + owned sleeve + old Close Long -> must still send (recovery replay).
  M1 mutation: removing the owned sleeve makes the close-sent assertion fail (detector is live).

Isolation: the follower dex cache is pinned to a known empty set, so entries are not blocked by
BUILDER_DEX_LIST_UNAVAILABLE. Pre-boot tests assert that block is empty, so they cannot pass for the
wrong reason.

Run:  python -m pytest -v test_zero_start_replay_pytest_20261209.py -p no:cacheprovider --trace off
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import time
from collections import defaultdict
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

FOLLOWER = "0x" + "c" * 40
LEADER_A = "0x" + "a" * 40
DAY, HOUR, STEP = 86_400_000, 3_600_000, 25


class _Resp:
    def __init__(self, data):
        self._d = data

    def json(self):
        return self._d


def _load_core(tmp: Path, monkeypatch):
    monkeypatch.setenv("HL_LIVE_AUDIT_DIR", str(tmp))
    monkeypatch.setenv("HL_LIVE_WS_ENABLED", "0")
    monkeypatch.setenv("HL_LIVE_MOCK_SEND", "1")
    monkeypatch.setenv("HL_LIVE_SCOPE_SWEEP_THREAD", "0")
    monkeypatch.setenv("HL_LIVE_PREWARM_SYMBOL_META", "0")
    monkeypatch.setenv("HL_LIVE_PREWARM_SDK_CLIENT", "0")
    monkeypatch.setenv("HL_LIVE_LEADER_POLL_INTERVAL_SEC", "0")
    monkeypatch.setenv("HL_LIVE_MIDS_CACHE_TTL_SEC", "-1")
    monkeypatch.setenv("HL_LIVE_LIQ_PARITY", "0")
    monkeypatch.setenv("HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS", "0")
    monkeypatch.setenv("HL_LIVE_ENV_FILE", "/nonexistent")  # never read a real .env / key
    sys.modules.pop("HL_Live_Copy_Service_Core", None)
    return importlib.import_module("HL_Live_Copy_Service_Core")


def _marker_path(c) -> Path:
    return Path(c.CORE_RUNTIME_STATE_FILE).parent / "ZERO_AUTH.json"


def _setup(tmp: Path, monkeypatch, *, state, marker, window_rows, owned_sleeve_size):
    """Build a core. state: None (no file), dict (written), or str (raw text).
    marker: None (no file), dict (written), or str (raw text)."""
    import requests

    c = _load_core(tmp, monkeypatch)

    def offline(*_a, **_k):
        raise RuntimeError("offline test: no network")

    monkeypatch.setattr(requests, "get", offline)
    monkeypatch.setattr(c.requests, "get", offline)
    c.USER_WALLET = FOLLOWER
    now = c.utc_now_ms()
    px = {"EN00": 100.0, "MF00": 100.0}
    c.MIDS_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else {k: str(v) for k, v in px.items()}
    c.LEADER_MIDS_FETCHER = c.MIDS_FETCHER
    exposure = {"assetPositions": [], "marginSummary": {"accountValue": "1000000"}}
    c.EXPOSURE_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else dict(exposure)
    c.LEADER_FETCHER = c.EXPOSURE_FETCHER
    # Isolation: a known, empty follower dex set so entries are not blocked by the builder list.
    c._FOLLOWER_DEX_NAMES["names"] = set()
    c._FOLLOWER_DEX_NAMES["ms"] = now
    c.atomic_write_json(
        c.LIVE_CONFIG_FILE,
        dict(
            auto_send_enabled=True,
            global_controls=dict(min_notional=1, max_order_notional_usd=100000, send_mode="ON"),
            wallets={LEADER_A: dict(enabled=True, mode="ON", copy_mode="fixed", fixed_notional=12)},
        ),
    )

    def raw(coin, side, dirn, age, size, tag):
        keys = ("coin", "px", "sz", "side", "dir", "time", "hash")
        return dict(zip(keys, (coin, "100.0", str(size), side, dirn, now - age, tag)))

    window = {LEADER_A: [raw(*r) for r in window_rows]}

    def fake_post(url, json=None, timeout=None, **_k):
        if (json or {}).get("type") == "userFillsByTime":
            w, s, e = json["user"], json["startTime"], json["endTime"]
            return _Resp([f for f in window.get(w, []) if s <= f["time"] <= e])
        raise RuntimeError("offline test: no network")

    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.setattr(c.requests, "post", fake_post)

    state_path = Path(c.CORE_RUNTIME_STATE_FILE)
    mk_path = _marker_path(c)
    for path, val in ((state_path, state), (mk_path, marker)):
        if val is None:
            if path.exists():
                path.unlink()
        elif isinstance(val, str):
            path.write_text(val, encoding="utf-8")
        else:
            c.atomic_write_json(path, val)

    core = c.LiveCopyCore(source_csv=tmp / "none.csv")
    core.sender._pre_send_ownership_gate = lambda intent: (True, {})
    core.async_dispatch = True
    core._hot_stop_event.set()
    for t in core._hot_threads:
        t.join(timeout=2)
    core._hot_stop_event.clear()
    core._last_leader_poll_ms = 0
    if owned_sleeve_size:
        core.ledger.sleeve(LEADER_A, "EN00")["signed_size"] = owned_sleeve_size
        core.ledger._recompute_net(core.ledger.data)
    return c, core, now


def _drain(core):
    while core.hot_backlog() > 0:
        for idx in range(len(core._hot_queues)):
            for q in (core._prio_queues[idx], core._hot_queues[idx]):
                batch = [q.get_nowait() for _ in range(min(STEP, q.qsize()))]
                if not batch:
                    continue
                core._run_plan(idx, core._plan_batch(batch))
                core._release_queued(batch, q)


def _journal(c):
    per = defaultdict(list)
    for r in c.read_csv_rows(c.SEND_ATTEMPTS_CSV):
        k = str(r.get("leader_fill_id") or "").strip()
        if k:
            per[k].append(("sent", str(r.get("status") or ""), str(r.get("terminal_state") or "")))
    for r in c.read_csv_rows(c.RECONCILIATION_CSV):
        k = str(r.get("leader_fill_id") or "").strip()
        t = str(r.get("terminal_state") or "").strip()
        if k and t:
            per[k].append(("terminal", str(r.get("status") or ""), t))
    return per


def _fid(core, row, now):
    coin, side, dirn, age, size, tag = row
    keys = ("coin", "px", "sz", "side", "dir", "time", "hash")
    rec = dict(zip(keys, (coin, "100.0", str(size), side, dirn, now - age, tag)))
    f = core.ingestor.parse_fill(LEADER_A, rec, "POLL")
    assert f is not None, rec
    return f.leader_fill_id


def _fresh_marker(now_ms):
    return {"generation_id": "gen-test-1", "written_at_ms": now_ms, "procedure": "zero-restart"}


def _state_with_live_start(days_back):
    return {"live_start_ms": int(time.time() * 1000) - days_back * DAY, "last_leader_poll_cursor_ms": {}}


PRE_BOOT_ROW = ("EN00", "B", "Open Long", 2 * DAY, 1.0, "pre_boot_2d")
OLD_CLOSE_ROW = ("EN00", "A", "Close Long", 6 * DAY, 5.0, "old_close_6d")


# ---- Z1-Z5: zero-restart marker and state contract ------------------------------------------------

def test_z1_no_marker_and_no_state_fails_loud(tmp_path, monkeypatch):
    with pytest.raises(Exception):
        _setup(tmp_path, monkeypatch, state=None, marker=None, window_rows=[], owned_sleeve_size=None)


def test_z2_fresh_marker_seeds_pristine_at_now_and_is_consumed_once(tmp_path, monkeypatch):
    now_ms = int(time.time() * 1000)
    c, core, now = _setup(
        tmp_path,
        monkeypatch,
        state=None,
        marker=_fresh_marker(now_ms),
        window_rows=[PRE_BOOT_ROW],
        owned_sleeve_size=None,
    )
    st = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
    assert abs(int(st.get("live_start_ms") or 0) - now) < 60_000, f"live_start not seeded at now: {st}"
    assert not _marker_path(c).exists(), "authorization marker was not consumed"
    core.stop()


def test_z3_no_marker_with_state_is_recovery_and_does_not_reset_live_start(tmp_path, monkeypatch):
    state = _state_with_live_start(days_back=40)
    c, core, now = _setup(
        tmp_path, monkeypatch, state=state, marker=None, window_rows=[], owned_sleeve_size=None
    )
    st = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
    assert int(st.get("live_start_ms") or 0) == state["live_start_ms"], (
        f"recovery reset live_start: before={state['live_start_ms']} after={st.get('live_start_ms')}"
    )
    core.stop()


def test_z4_corrupt_marker_fails_loud(tmp_path, monkeypatch):
    with pytest.raises(Exception):
        _setup(tmp_path, monkeypatch, state=None, marker="{ not json", window_rows=[], owned_sleeve_size=None)


def test_z5_corrupt_state_fails_loud_not_silent_pristine(tmp_path, monkeypatch):
    raised = None
    try:
        c, core, now = _setup(
            tmp_path, monkeypatch, state="{ not json", marker=None, window_rows=[PRE_BOOT_ROW], owned_sleeve_size=None
        )
    except Exception as e:  # noqa: BLE001 - loud failure at construction is a pass
        raised = e
    if raised is not None:
        return
    sm = core.run_cycle(use_source_csv=False, poll_live=True)
    core.stop()
    assert sm.fatal_errors > 0 or not sm.ok, (
        f"corrupt state silently treated as pristine: ok={sm.ok} fatal={sm.fatal_errors}"
    )


# ---- pre-boot isolation (strengthened) ------------------------------------------------------------

def test_pristine_pre_boot_history_never_sends_and_is_not_blocked_by_builder_list(tmp_path, monkeypatch):
    c, core, now = _setup(
        tmp_path,
        monkeypatch,
        state=None,
        marker=_fresh_marker(int(time.time() * 1000)),
        window_rows=[PRE_BOOT_ROW],
        owned_sleeve_size=None,
    )
    fid = _fid(core, PRE_BOOT_ROW, now)
    sm = core.run_cycle(use_source_csv=False, poll_live=True)
    _drain(core)
    rows = _journal(c).get(fid, [])
    assert sm.ok and sm.fatal_errors == 0, sm.poll_loop_status
    assert sm.entry_sends_blocked_reason == "", (
        f"test is not isolated: entries blocked by {sm.entry_sends_blocked_reason}"
    )
    assert not any(k == "sent" for k, _s, _t in rows), f"pre-boot history was sent: {rows}"
    core.stop()


# ---- A2: cleared cursor + owned sleeve + old Close Long must still send ---------------------------

def _run_close_case(tmp_path, monkeypatch, owned_sleeve_size):
    c, core, now = _setup(
        tmp_path,
        monkeypatch,
        state=_state_with_live_start(days_back=40),
        marker=None,
        window_rows=[OLD_CLOSE_ROW],
        owned_sleeve_size=owned_sleeve_size,
    )
    fid = _fid(core, OLD_CLOSE_ROW, now)
    sm = core.run_cycle(use_source_csv=False, poll_live=True)
    _drain(core)
    rows = _journal(c).get(fid, [])
    core.stop()
    return sm, rows


def test_a2_cleared_cursor_with_owned_sleeve_still_sends_old_close_long(tmp_path, monkeypatch):
    sm, rows = _run_close_case(tmp_path, monkeypatch, owned_sleeve_size=5.0)
    assert sm.ok and sm.fatal_errors == 0, sm.poll_loop_status
    assert any(k == "sent" for k, _s, _t in rows), (
        f"old Close Long with owned sleeve was not sent after cursor clear: rows={rows}"
    )


def test_m1_mutation_removing_owned_sleeve_makes_close_check_fail(tmp_path, monkeypatch):
    """Mutation: the owned sleeve is removed. The same close must then NOT send, so the A2
    positive assertion would fail. This proves the A2 check is discriminating."""
    _sm, rows = _run_close_case(tmp_path, monkeypatch, owned_sleeve_size=0)
    sent = any(k == "sent" for k, _s, _t in rows)
    assert not sent, f"mutation did not remove the close: rows={rows}"
