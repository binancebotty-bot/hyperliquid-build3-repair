#!/usr/bin/env python3
"""[SG ruling 10:57Z] cursor cleared, wallets enabled 12 days ago: fills after enabled_at are missed and must replay at any age.

Red-first missed-fills proof: the backstop poll must not silently drop fills by age.

Offline engine replay. Seams: an in-memory userFillsByTime via requests.post honouring startTime/
endTime, MIDS/EXPOSURE fetchers, HL_LIVE_MOCK_SEND, ownership gate allowed, hot workers stopped and
drained with _plan_batch/_run_plan/_release_queued. Engine: poll start = max(cursor - OVERLAP,
now - max(POLL_WINDOW_MS, HL_LIVE_POLL_MAX_CATCHUP_MS, 7d)); cursor key last_leader_poll_cursor_ms;
leader_cursor_next(wallet, ms) holds it for queued/deferred fills.

Expected RED: A_ANY_AGE on the 10d-1h and 8d entries (older than the 7-day cap). Run from
_archive/hl_stage2: HL_LIVE_ENV_FILE=/nonexistent python -u test_core_missed_fills_any_age.py
"""

from __future__ import annotations

import os, sys, tempfile
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []
FOLLOWER = "0x" + "c" * 40
LEADER_A = "0x" + "a" * 40
LEADER_B = "0x" + "b" * 40
DAY, HOUR, STEP = 86_400_000, 3_600_000, 25


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print(
        "RESULT::%s_%s%s"
        % (name, "PASS" if cond else "FAIL", (" | " + detail) if detail else "")
    )


def main():
    tmp = Path(tempfile.mkdtemp(prefix="mfany_"))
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
    os.environ["HL_LIVE_ENV_FILE"] = "/nonexistent"  # never read a real .env / key

    import requests
    import HL_Live_Copy_Service_Core as c

    def offline(*_a, **_k):
        raise RuntimeError("offline test: no network")

    requests.get = offline
    c.requests.get = offline
    c.USER_WALLET = FOLLOWER
    now = c.utc_now_ms()
    live_start_ms = now - 40 * DAY
    px = {
        n: 100.0
        for n in ("MF00", "MF01", "EN00", "EN01", "EN02", "EN03", "NS00", "BP00")
    }
    c.MIDS_FETCHER = lambda p: (
        [] if p.get("type") == "perpDexs" else {k: str(v) for k, v in px.items()}
    )
    c.LEADER_MIDS_FETCHER = c.MIDS_FETCHER
    exposure = {"assetPositions": [], "marginSummary": {"accountValue": "1000000"}}
    c.EXPOSURE_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else dict(exposure)
    c.LEADER_FETCHER = c.EXPOSURE_FETCHER
    wallets = {
        # enabled_at_ms set = a newly enabled wallet, which must resolve its explicit sender_alias (admission gate, 10 Dec)
        w: dict(enabled=True, mode="ON", copy_mode="fixed", fixed_notional=12, enabled_at_ms=c.utc_now_ms() - 12 * DAY,
                sender_alias=("alias-a" if w == LEADER_A else "alias-b"))
        for w in (LEADER_A, LEADER_B)
    }
    c.atomic_write_json(
        c.LIVE_CONFIG_FILE,
        dict(
            auto_send_enabled=True,
            global_controls=dict(min_notional=1, max_order_notional_usd=100000, send_mode="ON"),
            wallets=wallets,
        ),
    )

    native_tid = 1000

    def raw(coin, side, dirn, age, size, tag):
        nonlocal native_tid
        native_tid += 1
        keys = ("coin", "px", "sz", "side", "dir", "time", "hash", "tid")
        return dict(zip(keys, (coin, "100.0", str(size), side, dirn, now - age, tag, native_tid)))

    window = {LEADER_A: [], LEADER_B: []}
    r10d1h = raw("EN00", "B", "Open Long", 10 * DAY + HOUR, 1.0, "a10d1h")
    r8d = raw("EN01", "B", "Open Long", 8 * DAY, 1.0, "a8d")
    r2d = raw("EN02", "B", "Open Long", 2 * DAY, 1.0, "a2d")
    r1h = raw("EN03", "B", "Open Long", HOUR, 1.0, "a1h")
    rclose6d = raw("MF00", "A", "Close Long", 6 * DAY, 5.0, "aclose6d")
    rnosleeve3d = raw("NS00", "A", "Close Long", 3 * DAY, 1.0, "anosleeve3d")
    rpre41d = raw("BP00", "B", "Open Long", 41 * DAY, 1.0, "bpre41d")
    window[LEADER_A] = [r10d1h, r8d, r2d, r1h, rclose6d, rnosleeve3d]
    window[LEADER_B] = [
        rpre41d
    ]  # older than the 7-day cap: the poll must never return it

    class _Resp:
        def __init__(self, data):
            self._d = data

        def json(self):
            return self._d

    def fake_post(url, json=None, timeout=None, **_k):
        if (json or {}).get("type") == "userFillsByTime":
            w, s, e = json["user"], json["startTime"], json["endTime"]
            return _Resp([f for f in window.get(w, []) if s <= f["time"] <= e])
        raise RuntimeError("offline test: no network")

    requests.post = fake_post
    c.requests.post = fake_post

    # Seed the durable state BEFORE constructing the core so live_start_ms is the real cutover.
    st = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
    st["live_start_ms"] = live_start_ms
    st["last_leader_poll_cursor_ms"] = {}  # CR-REPLAY: no cursor, backstop starts at now-24h
    c.atomic_write_json(c.CORE_RUNTIME_STATE_FILE, st)

    # a live cycle always has a fresh validated follower stamp: the per-decision gate fails closed without one (10 Dec)
    import json as _json, time as _time
    with open(os.path.join(os.environ["HL_LIVE_AUDIT_DIR"], "copy_poll_state.json"), "w") as _f:
        _json.dump({"last_copy_poll_ms": int(_time.time() * 1000), "last_exchange_snapshot_refresh_ms": int(_time.time() * 1000)}, _f)
    core = c.LiveCopyCore(source_csv=tmp / "none.csv")
    core.sender._pre_send_ownership_gate = lambda intent: (
        True,
        {},
    )  # live exchange read, stubbed
    core.async_dispatch = True
    core._hot_stop_event.set()
    for t in core._hot_threads:
        t.join(timeout=2)
    core._hot_stop_event.clear()  # _run_plan's lane loop needs this clear
    core._last_leader_poll_ms = 0
    core.ledger.sleeve(LEADER_A, "MF00")[
        "signed_size"
    ] = 5.0  # owned sleeve: close 6d is a real exit
    core.ledger._recompute_net(core.ledger.data)

    def fid(wallet, r):
        f = core.ingestor.parse_fill(wallet, r, "POLL")
        assert f is not None, r
        return f.leader_fill_id

    labels = {
        "10d-1h": (LEADER_A, r10d1h),
        "8d": (LEADER_A, r8d),
        "2d": (LEADER_A, r2d),
        "1h": (LEADER_A, r1h),
        "close6d": (LEADER_A, rclose6d),
        "nosleeve3d": (LEADER_A, rnosleeve3d),
        "pre41d_b": (LEADER_B, rpre41d),
    }
    ids = {k: fid(w, r) for k, (w, r) in labels.items()}

    def drain():
        while core.hot_backlog() > 0:
            for idx in range(len(core._hot_queues)):
                for q in (core._prio_queues[idx], core._hot_queues[idx]):
                    batch = [q.get_nowait() for _ in range(min(STEP, q.qsize()))]
                    if not batch:
                        continue
                    core._run_plan(idx, core._plan_batch(batch))
                    core._release_queued(batch, q)

    def journal():
        per = defaultdict(list)
        sa, rec = (
            c.read_csv_rows(c.SEND_ATTEMPTS_CSV),
            c.read_csv_rows(c.RECONCILIATION_CSV),
        )
        for r in sa:
            k = str(r.get("leader_fill_id") or "").strip()
            if k:
                per[k].append(
                    (
                        "sent",
                        str(r.get("status") or ""),
                        str(r.get("terminal_state") or ""),
                    )
                )
        for r in rec:
            k = str(r.get("leader_fill_id") or "").strip()
            t = str(r.get("terminal_state") or "").strip()
            if k and t:  # a fill-scoped terminal reconciliation row
                per[k].append(("terminal", str(r.get("status") or ""), t))
        return per, len(sa), len(rec)

    # ---- scenario A source: one poll over A and B; scenario C checked before drain ----------------
    sm = core.run_cycle(use_source_csv=False, poll_live=True)
    check("CYCLE1_OK", sm.ok and sm.fatal_errors == 0, sm.poll_loop_status)
    cur_a, cur_b = (
        core.leader_cursor_next(LEADER_A, now),
        core.leader_cursor_next(LEADER_B, now),
    )
    check(
        "C_PER_LEADER",
        cur_b == now and cur_a < now,
        f"A={cur_a} B={cur_b} proposed={now}",
    )
    drain()
    check("QUEUES_EMPTY", core.hot_backlog() == 0)
    per, sa_n, _rec_n = journal()

    missing = [
        f"{k}={ids[k]}" for k in ("10d-1h", "8d", "2d", "1h") if not per.get(ids[k])
    ]
    check("A_ANY_AGE", not missing, "no send/terminal: " + ",".join(missing))
    owned = per.get(ids["close6d"], [])
    check(
        "A_OWNED_CLOSE_SENT", any(k == "sent" for k, _s, _t in owned), f"rows={owned}"
    )
    nsrows = per.get(ids["nosleeve3d"], [])
    ns_sent = any(k == "sent" for k, _s, _t in nsrows)
    ns_term = any(k == "terminal" for k, _s, _t in nsrows)
    check("E_NO_SLEEVE_NO_ORDER", ns_term and not ns_sent, f"rows={nsrows}")

    # ---- scenario B: re-poll the same window adds nothing ----------------------------------------
    st = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
    st["last_leader_poll_cursor_ms"] = {}  # CR-REPLAY: no cursor, backstop starts at now-24h
    c.atomic_write_json(c.CORE_RUNTIME_STATE_FILE, st)
    core._last_leader_poll_ms = 0
    before_per, before_sa, _ = journal()
    before_rows = Counter((f, k) for f, v in before_per.items() for (k, _s, _t) in v)
    sm2 = core.run_cycle(use_source_csv=False, poll_live=True)
    drain()
    after_per, after_sa, _ = journal()
    after_rows = Counter((f, k) for f, v in after_per.items() for (k, _s, _t) in v)
    check("CYCLE2_OK", sm2.ok and sm2.fatal_errors == 0, sm2.poll_loop_status)
    check("B_NO_NEW_SEND", after_sa == before_sa, f"{before_sa}->{after_sa}")
    check("B_NO_NEW_TERMINAL", after_rows == before_rows, str(sum(after_rows.values())))

    # ---- scenario D: a fill older than live_start_ms is never sent --------------------------------
    # With live_start 40d and a 7-day poll cap this fill cannot arrive through the poll; offer it
    # through the same dispatch path a WS/CSV delivery would use and prove the cutover gate refuses.
    pre_fill = core.ingestor.parse_fill(LEADER_B, rpre41d, "POLL")
    before_sa = len(c.read_csv_rows(c.SEND_ATTEMPTS_CSV))
    core._dispatch_fill(pre_fill)
    drain()
    per_d, sa_d, _ = journal()
    drows = per_d.get(ids["pre41d_b"], [])
    d_sent = any(k == "sent" for k, _s, _t in drows)
    # Pre-start history is silent by design (engine: PRE_START_HISTORY_SILENT, "cursor only, no rows"):
    # no send, no sent row, and no reconciliation row for the history fill.
    d_status = core._process_leader_fill(pre_fill, None, "")[1]
    check("D_PRE_CUTOVER_NOT_SENT", not d_sent and sa_d == before_sa, f"rows={drows}")
    check("D_PRE_START_HISTORY_SILENT", d_status == "PRE_START_HISTORY_SILENT" and not drows, f"status={d_status} rows={drows}")

    core.stop()
    failed = [n for n, ok in RESULTS if not ok]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
