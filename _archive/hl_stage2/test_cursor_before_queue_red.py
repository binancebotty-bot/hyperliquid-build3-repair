#!/usr/bin/env python3
"""Crash-window proof: a poll cursor must not pass fills before queueing."""

from __future__ import annotations

import os
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []
FOLLOWER = "0x" + "c" * 40
LEADER = "0x" + "a" * 40
DAY, HOUR = 86_400_000, 3_600_000


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if detail else ""))


def main():
    tmp = Path(tempfile.mkdtemp(prefix="cursorcrash_"))
    os.environ["HL_LIVE_AUDIT_DIR"] = str(tmp)
    os.environ["HL_LIVE_WS_ENABLED"] = "0"
    os.environ["HL_LIVE_MOCK_SEND"] = "1"
    os.environ["HL_LIVE_SCOPE_SWEEP_THREAD"] = "0"
    os.environ["HL_LIVE_PREWARM_SYMBOL_META"] = "0"
    os.environ["HL_LIVE_PREWARM_SDK_CLIENT"] = "0"
    os.environ["HL_LIVE_LEADER_POLL_INTERVAL_SEC"] = "0"
    os.environ["HL_LIVE_MIDS_CACHE_TTL_SEC"] = "-1"
    os.environ["HL_LIVE_LIQ_PARITY"] = "0"
    os.environ["HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS"] = "0"
    os.environ["HL_LIVE_ENV_FILE"] = "/nonexistent"

    import HL_Live_Copy_Service_Core as c
    from types import SimpleNamespace

    def offline(*_a, **_k):
        raise RuntimeError("offline test: no network")

    c.requests = SimpleNamespace(get=offline, post=offline)
    c.USER_WALLET = FOLLOWER
    now = c.utc_now_ms()
    fill_raw = {
        "coin": "EN00", "px": "100.0", "sz": "1.0", "side": "B",
        "dir": "Open Long", "time": now - 2 * HOUR, "hash": "cursor-crash-fill", "tid": 91201,
    }
    px = {"EN00": "100.0"}
    c.MIDS_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else dict(px)
    c.LEADER_MIDS_FETCHER = c.MIDS_FETCHER
    exposure = {"assetPositions": [], "marginSummary": {"accountValue": "1000000"}}
    c.EXPOSURE_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else dict(exposure)
    c.LEADER_FETCHER = c.EXPOSURE_FETCHER
    c.atomic_write_json(
        c.LIVE_CONFIG_FILE,
        dict(
            auto_send_enabled=True,
            global_controls=dict(min_notional=1, max_order_notional_usd=100000),
            wallets={LEADER: dict(enabled=True, mode="ON", copy_mode="fixed", fixed_notional=12)},
        ),
    )

    class _Resp:
        def __init__(self, data):
            self._data = data

        def raise_for_status(self):
            pass

        def json(self):
            return self._data

    def fake_post(url, json=None, timeout=None, **_k):
        if (json or {}).get("type") == "userFillsByTime":
            w, start, end = json["user"], json["startTime"], json["endTime"]
            return _Resp([fill_raw] if w == LEADER and start <= fill_raw["time"] <= end else [])
        raise RuntimeError("offline test: no network")

    c.requests.post = fake_post

    state = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
    state["live_start_ms"] = now - 40 * DAY
    state["last_leader_poll_cursor_ms"] = {LEADER: now - 10 * DAY}
    c.atomic_write_json(c.CORE_RUNTIME_STATE_FILE, state)

    def new_core():
        core = c.LiveCopyCore(source_csv=tmp / "none.csv")
        core.sender._pre_send_ownership_gate = lambda _intent: (True, {})
        core.async_dispatch = True
        core._hot_stop_event.set()
        for thread in core._hot_threads:
            thread.join(timeout=2)
        core._hot_stop_event.clear()
        core._last_leader_poll_ms = 0
        return core

    def drain(core):
        while core.hot_backlog() > 0:
            for idx in range(len(core._hot_queues)):
                for queue in (core._prio_queues[idx], core._hot_queues[idx]):
                    batch = [queue.get_nowait() for _ in range(min(25, queue.qsize()))]
                    if batch:
                        core._run_plan(idx, core._plan_batch(batch))
                        core._release_queued(batch, queue)

    def journal():
        rows = defaultdict(list)
        for row in c.read_csv_rows(c.SEND_ATTEMPTS_CSV):
            fid = str(row.get("leader_fill_id") or "").strip()
            if fid:
                rows[fid].append("send")
        for row in c.read_csv_rows(c.RECONCILIATION_CSV):
            fid = str(row.get("leader_fill_id") or "").strip()
            if fid and str(row.get("terminal_state") or "").strip():
                rows[fid].append("terminal")
        return rows

    core = new_core()
    expected_id = f"hl-execution:{LEADER}:91201"
    fill = core.ingestor.parse_fill(LEADER, fill_raw, "POLL", native_transport=True)
    assert fill is not None and fill.leader_fill_id == expected_id
    original_collapse = c.collapse_stale_runs
    crashed = []

    def crash_before_queue(*_a, **_k):
        crashed.append(True)
        raise RuntimeError("simulated process stop after cursor persistence")

    c.collapse_stale_runs = crash_before_queue
    try:
        interrupted = core.run_cycle(use_source_csv=False, poll_live=True)
        check(
            "CRASH_SEAM_REACHED",
            bool(crashed) and not interrupted.ok and interrupted.fatal_errors > 0,
            f"fatal_errors={interrupted.fatal_errors}",
        )
    finally:
        c.collapse_stale_runs = original_collapse
        core.stop()

    saved = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
    saved_cursor = (saved.get("last_leader_poll_cursor_ms") or {}).get(LEADER, 0)
    check(
        "CURSOR_STAYS_BEHIND_UNHANDLED_FILL",
        bool(crashed) and saved_cursor < fill_raw["time"],
        str(saved_cursor),
    )

    restarted = new_core()
    sm = restarted.run_cycle(use_source_csv=False, poll_live=True)
    drain(restarted)
    rows = journal().get(expected_id, [])
    check("RESTART_REPLAYED_FILL", bool(rows), f"id={fill.leader_fill_id} rows={rows} ok={sm.ok}")
    restarted.stop()

    failed = [name for name, ok in RESULTS if not ok]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
