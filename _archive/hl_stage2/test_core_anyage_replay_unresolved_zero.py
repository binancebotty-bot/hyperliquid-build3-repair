#!/usr/bin/env python3
"""Code-path proof: a multi-week-old durable cursor replays EVERY missed leader fill (Boss ruling 12-10).

Boss ruling 12-10: missed fills in any outage must be replayed from the durable cursor at ANY age
(no 7-day clamp). Checklist line 21: replay must end with UNRESOLVED at 0.

Offline. Drives the real engine poll path (run_cycle -> leader_poll_start_ms -> poll_hyperliquid_fills ->
_dispatch_fill / hot workers) against an in-memory userFillsByTime that honours startTime/endTime. The
leader cursor is 35 days old. Asserts:
  - every missed fill inside the live window (34d, 21d, 9d, 2d, 1h, and a 15d close of an owned sleeve)
    gets exactly one send or terminal row (UNRESOLVED == 0, no dropped fill);
  - each fill has at most one SEND_ATTEMPTS row (no duplicate sends), and a second cycle over the same
    window adds no send and no terminal row;
  - a fill older than the live-start cutover (61d) is never sent.
Entries first wait as REPLAY_DEFERRED (held, not lost) until the exchange snapshot stamp is fresh; the test
then makes the truth readable and re-offers the held entries. A fill is open while it is held.

Red check (recorded 2026-12-10): the same test against a copy of the core with a 7-day clamp on the leader poll
start FAILS (34d, 21d, 9d and the 15d close are never replayed); against the real core it PASSES.

Run from _archive/hl_stage2:  HL_LIVE_ENV_FILE=/nonexistent python -u test_core_anyage_replay_unresolved_zero.py
"""

from __future__ import annotations

import os, sys, tempfile, time
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []
FOLLOWER = "0x" + "c" * 40
LEADER_A = "0x" + "a" * 40
LEADER_B = "0x" + "b" * 40
DAY, HOUR, STEP = 86_400_000, 3_600_000, 25
CURSOR_AGE = 35 * DAY


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if detail else ""))


def main():
    tmp = Path(tempfile.mkdtemp(prefix="anyage_"))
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
    live_start_ms = now - 60 * DAY
    px = {n: 100.0 for n in ("MF00", "EN00", "EN01", "EN02", "EN03", "BP00")}
    c.MIDS_FETCHER = lambda p: ([] if p.get("type") == "perpDexs" else {k: str(v) for k, v in px.items()})
    c.LEADER_MIDS_FETCHER = c.MIDS_FETCHER
    # Follower mids are read through the shared transport (post_many), not MIDS_FETCHER directly: answer
    # allMids there so entries are priced by a fresh follower-network mid, as on a live run.
    _orig_post_many = c._XNET.post_many

    def _mids_post_many(fetcher, payloads, *a, **k):
        if payloads and all(p.get("type") == "allMids" for p in payloads):
            return [{"ok": True, "data": {kk: str(v) for kk, v in px.items()}} for _p in payloads]
        return _orig_post_many(fetcher, payloads, *a, **k)

    c._XNET.post_many = _mids_post_many
    # Follower DEX list: the default DEX only (perpDexs is unknown offline; None would price nothing).
    c._FOLLOWER_DEX_NAMES.update(names=set(), ms=c.utc_now_ms())
    exposure = {"assetPositions": [], "marginSummary": {"accountValue": "1000000"}}
    c.EXPOSURE_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else dict(exposure)
    c.LEADER_FETCHER = c.EXPOSURE_FETCHER
    wallets = {
        w: dict(enabled=True, sender_alias=f"alias-{w}", mode="ON", copy_mode="fixed", fixed_notional=12)
        for w in (LEADER_A, LEADER_B)
    }
    c.atomic_write_json(
        c.LIVE_CONFIG_FILE,
        dict(auto_send_enabled=True,
             global_controls=dict(min_notional=1, max_order_notional_usd=100000, send_mode="ON", min_24h_notional_usd=0),
             wallets=wallets),
    )

    def raw(coin, side, dirn, age, size, tag):
        keys = ("coin", "px", "sz", "side", "dir", "time", "hash", "tid")
        tids = dict(a34d=1001, a21d=1002, a9d=1003, a2d=1004, a1h=1005, aclose15d=1006, bpre61d=1007)
        return dict(zip(keys, (coin, "100.0", str(size), side, dirn, now - age, tag, tids[tag])))

    r34d = raw("EN00", "B", "Open Long", 34 * DAY, 1.0, "a34d")
    r21d = raw("EN01", "B", "Open Long", 21 * DAY, 1.0, "a21d")
    r9d = raw("EN02", "B", "Open Long", 9 * DAY, 1.0, "a9d")
    r2d = raw("EN03", "B", "Open Long", 2 * DAY, 1.0, "a2d")
    r1h = raw("EN00", "B", "Open Long", HOUR, 1.0, "a1h")
    rclose15d = raw("MF00", "A", "Close Long", 15 * DAY, 5.0, "aclose15d")
    rpre61d = raw("BP00", "B", "Open Long", 61 * DAY, 1.0, "bpre61d")
    window = {LEADER_A: [r34d, r21d, r9d, r2d, r1h, rclose15d], LEADER_B: [rpre61d]}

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

    # A validated exchange snapshot (stamp == disk snapshot id), else every held entry reads COPY_POLL_STALE.
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"snapshot_id": "anyage-snap", "ms": now})
    c.atomic_write_json(c.COPY_POLL_STATE_FILE, {"last_exchange_snapshot_id": "anyage-snap", "last_copy_poll_ms": now,
                                                 "last_exchange_snapshot_refresh_ms": now})
    st = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
    st["live_start_ms"] = live_start_ms
    st["last_leader_poll_cursor_ms"] = {w: now - CURSOR_AGE for w in window}
    c.atomic_write_json(c.CORE_RUNTIME_STATE_FILE, st)

    core = c.LiveCopyCore(source_csv=tmp / "none.csv")
    core.sender._pre_send_ownership_gate = lambda intent: (True, {})  # live exchange read, stubbed
    core.async_dispatch = True
    core._hot_stop_event.set()
    for t in core._hot_threads:
        t.join(timeout=2)
    core._hot_stop_event.clear()
    core._last_leader_poll_ms = 0
    core.ledger.sleeve(LEADER_A, "MF00")["signed_size"] = 5.0  # owned sleeve: the 15d close is a real exit
    core.ledger._recompute_net(core.ledger.data)

    def fid(wallet, r):
        f = core.ingestor.parse_fill(wallet, r, "POLL")
        assert f is not None, r
        return f.leader_fill_id

    labels = {
        "34d": (LEADER_A, r34d), "21d": (LEADER_A, r21d), "9d": (LEADER_A, r9d),
        "2d": (LEADER_A, r2d), "1h": (LEADER_A, r1h), "close15d": (LEADER_A, rclose15d),
        "pre61d_b": (LEADER_B, rpre61d),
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
        sent = Counter()
        per = defaultdict(list)
        for r in c.read_csv_rows(c.SEND_ATTEMPTS_CSV):
            k = str(r.get("leader_fill_id") or "").strip()
            if k:
                sent[k] += 1
                per[k].append(("sent", str(r.get("status") or ""), str(r.get("terminal_state") or "")))
        for r in c.read_csv_rows(c.RECONCILIATION_CSV):
            k = str(r.get("leader_fill_id") or "").strip()
            t = str(r.get("terminal_state") or "").strip()
            if k and t:
                per[k].append(("terminal", str(r.get("status") or ""), t))
        return per, sent

    # ---- cycle 1: the 35-day-old cursor must replay the whole window -----------------------------
    sm = core.run_cycle(use_source_csv=False, poll_live=True)
    check("CYCLE1_OK", sm.ok and sm.fatal_errors == 0, sm.poll_loop_status)
    drain()
    check("QUEUES_EMPTY", core.hot_backlog() == 0)
    per, sent = journal()
    check("OLD_ENTRIES_HELD_NOT_LOST", all(
        any(x[0] == "terminal" and x[2].startswith("REPLAY_DEFERRED") for x in per.get(ids[k], []))
        or any(x[0] == "sent" for x in per.get(ids[k], []))
        for k in ("34d", "21d", "9d", "2d")), f"rows={ {k: per.get(ids[k]) for k in ('34d','21d','9d','2d')} }")

    # The exchange truth becomes readable (copy poll and snapshot stamp fresh); the held entries are re-offered.
    t_now = c.utc_now_ms()
    c.atomic_write_json(c.COPY_POLL_STATE_FILE, {"last_exchange_snapshot_id": "anyage-snap", "last_copy_poll_ms": t_now,
                                                 "last_exchange_snapshot_refresh_ms": t_now})
    for _ in range(200):
        with core._deferred_lock:
            core._deferred = {k: (f, 0.0) for k, (f, _due) in core._deferred.items()}
        core._retry_held_entries()
        core._replay_due_held()
        drain()
        per, sent = journal()
        if not any(x[0] == "terminal" and x[2].startswith("REPLAY_DEFERRED") for k in labels for x in per.get(ids[k], [])):
            break
        time.sleep(0.02)

    # A fill folded into another fill's copy order (merged fills = one open intent) is resolved by that
    # order's row; its own reconciliation row says "merged with leader fill <primary>".
    merged = {
        str(r.get("leader_fill_id") or "").strip()
        for r in c.read_csv_rows(c.RECONCILIATION_CSV)
        if str(r.get("notes") or "").startswith("merged with leader fill")
    }
    # A held fill (REPLAY_DEFERRED_*) is still open, not resolved: it must reach a send or a decided terminal.
    def _decided(rows):
        return [x for x in rows if x[0] == "sent" or not x[2].startswith("REPLAY_DEFERRED")]
    unresolved = [k for k in ("34d", "21d", "9d", "2d", "1h", "close15d")
                  if not _decided(per.get(ids[k], [])) and ids[k] not in merged]
    check("UNRESOLVED_ZERO", not unresolved, "open or missing: " + ",".join(unresolved)
          + " | rows=" + repr({k: per.get(ids[k]) for k in ("34d", "21d", "9d", "2d", "1h", "close15d")}))
    dups = [k for k in ids if sent.get(ids[k], 0) > 1]
    check("NO_DUPLICATE_SENDS", not dups, "more than one SEND_ATTEMPTS row for: " + ",".join(dups))
    owned = per.get(ids["close15d"], [])
    check("OWNED_CLOSE_15D_SENT", any(k == "sent" for k, _s, _t in owned), f"rows={owned}")
    pre = per.get(ids["pre61d_b"], [])
    check("PRE_CUTOVER_61D_NEVER_SENT", not any(k == "sent" for k, _s, _t in pre), f"rows={pre}")

    # ---- cycle 2: the same window again adds nothing ----------------------------------------------
    st = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
    st["last_leader_poll_cursor_ms"] = {w: now - CURSOR_AGE for w in window}
    c.atomic_write_json(c.CORE_RUNTIME_STATE_FILE, st)
    core._last_leader_poll_ms = 0
    before_per, before_sent = journal()
    before_rows = Counter((f, k) for f, v in before_per.items() for (k, _s, _t) in v)
    sm2 = core.run_cycle(use_source_csv=False, poll_live=True)
    drain()
    after_per, after_sent = journal()
    after_rows = Counter((f, k) for f, v in after_per.items() for (k, _s, _t) in v)
    check("CYCLE2_OK", sm2.ok and sm2.fatal_errors == 0, sm2.poll_loop_status)
    check("REPLAY_IDEMPOTENT_NO_NEW_SEND", after_sent == before_sent, f"{sum(before_sent.values())}->{sum(after_sent.values())}")
    check("REPLAY_IDEMPOTENT_NO_NEW_TERMINAL", after_rows == before_rows, str(sum(after_rows.values())))

    core.stop()
    failed = [n for n, ok in RESULTS if not ok]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
