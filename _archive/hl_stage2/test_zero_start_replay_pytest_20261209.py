"""R06 red-first pytest: pristine zero start and any-age replay from the durable cursor.

Caller-level: drives LiveCopyCore.run_cycle over an in-memory userFillsByTime window, offline.
Assumptions (stated, not from a written spec; correct them if the spec differs):
  A1 pristine start = no CORE_RUNTIME_STATE_FILE; live_start is set to boot time, so fills from
     before boot are cursor-only (PRE_START_HISTORY_SILENT) and never send.
  A2 a CLEARED cursor (empty last_leader_poll_cursor_ms) with an owned sleeve must still send an
     old Close Long: the close is a reduction of a position we opened, so age is no reason to drop it.
  A3 corrupt runtime state must fail loud (fatal error or raise), never silently reset to pristine.

Run from this directory:  python -m pytest -q test_zero_start_replay_pytest_20261209.py --trace off
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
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
    c = importlib.import_module("HL_Live_Copy_Service_Core")
    return c


def _setup(tmp: Path, monkeypatch, *, state, window_rows, owned_sleeve_size):
    """Build a core with the given durable state (None = no state file) and a leader window."""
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

    window = {
        LEADER_A: [raw(c_, s, d, age, sz, tag) for (c_, s, d, age, sz, tag) in window_rows]
    }

    def fake_post(url, json=None, timeout=None, **_k):
        if (json or {}).get("type") == "userFillsByTime":
            w, s, e = json["user"], json["startTime"], json["endTime"]
            return _Resp([f for f in window.get(w, []) if s <= f["time"] <= e])
        raise RuntimeError("offline test: no network")

    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.setattr(c.requests, "post", fake_post)

    if state is None:
        if os.path.exists(c.CORE_RUNTIME_STATE_FILE):
            os.remove(c.CORE_RUNTIME_STATE_FILE)
    elif isinstance(state, str):  # raw, possibly corrupt text
        Path(c.CORE_RUNTIME_STATE_FILE).write_text(state, encoding="utf-8")
    else:
        c.atomic_write_json(c.CORE_RUNTIME_STATE_FILE, state)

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


def _fid(core, r, wallet=LEADER_A):
    f = core.ingestor.parse_fill(wallet, r, "POLL")
    assert f is not None, r
    return f.leader_fill_id


@pytest.fixture
def tmp_audit(tmp_path):
    return tmp_path


def test_pristine_zero_start_never_sends_pre_boot_history(tmp_audit, monkeypatch):
    """A1: no state file = pristine. A fill from before boot is cursor-only, never sent."""
    window_rows = [("EN00", "B", "Open Long", 2 * DAY, 1.0, "pre_boot_2d")]
    c, core, now = _setup(
        tmp_audit, monkeypatch, state=None, window_rows=window_rows, owned_sleeve_size=None
    )
    fid = _fid(core, c_row(window_rows[0], now))
    sm = core.run_cycle(use_source_csv=False, poll_live=True)
    _drain(core)
    rows = _journal(c).get(fid, [])
    assert sm.ok and sm.fatal_errors == 0, sm.poll_loop_status
    assert not any(k == "sent" for k, _s, _t in rows), f"pre-boot history was sent: {rows}"
    core.stop()


def test_cleared_cursor_with_owned_sleeve_still_sends_old_close_long(tmp_audit, monkeypatch):
    """A2: cursor cleared to {} (durable state present), owned sleeve, Close Long 6 days old.

    The close reduces a position we opened; it must send regardless of age.
    """
    state = {"live_start_ms": None, "last_leader_poll_cursor_ms": {}}
    window_rows = [("EN00", "A", "Close Long", 6 * DAY, 5.0, "old_close_6d")]
    c, core, now = _setup(
        tmp_audit,
        monkeypatch,
        state=_state_with_live_start(state, tmp_audit),
        window_rows=window_rows,
        owned_sleeve_size=5.0,
    )
    fid = _fid(core, c_row(window_rows[0], now))
    sm = core.run_cycle(use_source_csv=False, poll_live=True)
    _drain(core)
    rows = _journal(c).get(fid, [])
    assert sm.ok and sm.fatal_errors == 0, sm.poll_loop_status
    assert any(k == "sent" for k, _s, _t in rows), (
        f"old Close Long with owned sleeve was not sent after cursor clear: rows={rows}"
    )
    core.stop()


def test_corrupt_runtime_state_fails_loud_not_silent_pristine(tmp_audit, monkeypatch):
    """A3: corrupt runtime state must fail loud (raise or fatal), not silently reset to pristine."""
    window_rows = [("EN00", "B", "Open Long", 2 * DAY, 1.0, "after_corrupt_2d")]
    raised = None
    try:
        c, core, now = _setup(
            tmp_audit,
            monkeypatch,
            state="{ this is not json",
            window_rows=window_rows,
            owned_sleeve_size=None,
        )
    except Exception as e:  # noqa: BLE001 - loud failure is the pass condition
        raised = e
        c = core = None
    if raised is not None:
        return  # loud at construction: pass
    sm = core.run_cycle(use_source_csv=False, poll_live=True)
    core.stop()
    assert sm.fatal_errors > 0 or not sm.ok, (
        f"corrupt state silently treated as pristine: ok={sm.ok} fatal={sm.fatal_errors} "
        f"status={sm.poll_loop_status}"
    )


def c_row(row, now):
    coin, side, dirn, age, size, tag = row
    keys = ("coin", "px", "sz", "side", "dir", "time", "hash")
    return dict(zip(keys, (coin, "100.0", str(size), side, dirn, now - age, tag)))


def _state_with_live_start(state, tmp: Path):
    """Durable state carries a live_start 40 days back, so the 6-day close is post-cutover."""
    st = dict(state)
    st["live_start_ms"] = int(__import__("time").time() * 1000) - 40 * DAY
    return st
