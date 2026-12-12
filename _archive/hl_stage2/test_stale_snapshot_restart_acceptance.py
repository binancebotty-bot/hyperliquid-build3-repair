#!/usr/bin/env python3
"""Behavioural restart acceptance for the stale-snapshot hold (offline, synthetic rows, mock send, no network, no key).

Three FRESH PROCESSES share one audit dir (real files on disk):
  P1  a stale WS-snapshot merged head (1 head + 2 siblings) is processed while the saved leader cursor is already BEYOND it
      -> the SAVED cursor must end at or before the earliest member (durable).
  P2  a new process polls (userFillsByTime fake that RETAINS the three real fills) -> every exact id (head + each sibling)
      has a decision row (send_attempts or terminal reconciliation).
  P3  another new process polls again -> no duplicate rows.
NEGATIVE (out of provider retention): a second wallet whose fills the provider no longer returns stays UNRESOLVED: no decision row,
and its non-terminal deferral row stays on disk so the Invariant A measurement shows it (never a silent pass).
MUST FAIL on the pin 5f401c53 and PASS on the candidate. Run from _archive/hl_stage2: python test_stale_snapshot_restart_acceptance.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
FOLLOWER = "0x" + "c" * 40
LEADER_A = "0x" + "a" * 40   # provider retains its fills
LEADER_B = "0x" + "b" * 40   # provider no longer returns its fills (out of retention)
HOUR = 3_600_000


def boot(tmp):
    os.environ.update({"HL_LIVE_AUDIT_DIR": tmp, "HL_LIVE_WS_ENABLED": "0", "HL_LIVE_MOCK_SEND": "1", "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
                       "HL_LIVE_PREWARM_SYMBOL_META": "0", "HL_LIVE_PREWARM_SDK_CLIENT": "0", "HL_LIVE_LEADER_POLL_INTERVAL_SEC": "0",
                       "HL_LIVE_MIDS_CACHE_TTL_SEC": "-1", "HL_LIVE_LIQ_PARITY": "0", "HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "0",
                       "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64})
    sys.path.insert(0, str(HERE))
    import requests
    import HL_Live_Copy_Service_Core as c

    def offline(*_a, **_k):
        raise RuntimeError("offline test: no network")

    requests.get = offline
    c.requests.get = offline
    c.USER_WALLET = FOLLOWER
    now = int(os.environ["ACC_NOW"])
    px = {n: 100.0 for n in ("EN00", "EN01")}
    c.MIDS_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else {k: str(v) for k, v in px.items()}
    c.LEADER_MIDS_FETCHER = c.MIDS_FETCHER
    exposure = {"assetPositions": [], "marginSummary": {"accountValue": "1000000"}}
    c.EXPOSURE_FETCHER = lambda p: [] if p.get("type") == "perpDexs" else dict(exposure)
    c.LEADER_FETCHER = c.EXPOSURE_FETCHER
    keys = ("coin", "px", "sz", "side", "dir", "time", "hash", "tid")
    t0 = now - 3 * HOUR
    rows = {w: [dict(zip(keys, ("EN00", "100.0", "1.0", "B", "Open Long", t0 + 1000 * i, ("a" if w == LEADER_A else "b") + str(i),
                                2000 + i + (0 if w == LEADER_A else 10)))) for i in range(3)] for w in (LEADER_A, LEADER_B)}
    retained = {LEADER_A: rows[LEADER_A], LEADER_B: []}  # B is out of provider retention

    class _Resp:
        def __init__(self, d):
            self._d = d

        def json(self):
            return self._d

    def fake_post(url, json=None, timeout=None, **_k):
        if (json or {}).get("type") == "userFillsByTime":
            return _Resp([f for f in retained.get(json["user"], []) if json["startTime"] <= f["time"] <= json["endTime"]])
        raise RuntimeError("offline test: no network")

    requests.post = fake_post
    c.requests.post = fake_post
    wallets = {w: dict(enabled=True, sender_alias="alias-" + w, mode="ON", copy_mode="fixed", fixed_notional=12) for w in (LEADER_A, LEADER_B)}
    c.atomic_write_json(c.LIVE_CONFIG_FILE, dict(auto_send_enabled=True, global_controls=dict(min_notional=1, max_order_notional_usd=100000, send_mode="ON"), wallets=wallets))
    return c, now, rows, t0


def make_core(c, tmp):
    core = c.LiveCopyCore(source_csv=Path(tmp) / "none.csv")
    core.sender._pre_send_ownership_gate = lambda intent: (True, {})
    core.async_dispatch = True
    core._hot_stop_event.set()
    for t in core._hot_threads:
        t.join(timeout=2)
    core._hot_stop_event.clear()
    core._last_leader_poll_ms = 0
    return core


def drain(core):
    while core.hot_backlog() > 0:
        for idx in range(len(core._hot_queues)):
            for q in (core._prio_queues[idx], core._hot_queues[idx]):
                batch = [q.get_nowait() for _ in range(min(25, q.qsize()))]
                if batch:
                    core._run_plan(idx, core._plan_batch(batch))
                    core._release_queued(batch, q)


def decided(c):
    per = {}
    for r in c.read_csv_rows(c.SEND_ATTEMPTS_CSV):
        k = str(r.get("leader_fill_id") or "").strip()
        if k:
            per.setdefault(k, []).append(1)
    for r in c.read_csv_rows(c.RECONCILIATION_CSV):
        k, t = str(r.get("leader_fill_id") or "").strip(), str(r.get("terminal_state") or r.get("status") or "").strip()
        if k and t and not t.startswith(("FILL_PENDING", "REPLAY_DEFERRED", "STALE_WS_SNAPSHOT")):
            per.setdefault(k, []).append(1)
    return per


def phase(name, tmp):
    c, now, rows, t0 = boot(tmp)
    out = {"phase": name, "t0": t0}
    if name == "p1":
        st = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
        st["live_start_ms"] = now - 40 * 86_400_000
        st["last_leader_poll_cursor_ms"] = {LEADER_A: now - HOUR, LEADER_B: now - HOUR}  # cursor already BEYOND the batch
        c.atomic_write_json(c.CORE_RUNTIME_STATE_FILE, st)
        core = make_core(c, tmp)
        for w in (LEADER_A, LEADER_B):
            fills = [core.ingestor.parse_fill(w, r, "WS_SNAPSHOT") for r in rows[w]]
            out["ids_" + w] = [f.leader_fill_id for f in fills]
            out["status_" + w] = core._process_leader_fill(c.merge_leader_fills(fills), None, "")[1]
        core.stop()
    else:
        core = make_core(c, tmp)
        for w in (LEADER_A, LEADER_B):
            out["ids_" + w] = [core.ingestor.parse_fill(w, r, "POLL").leader_fill_id for r in rows[w]]
        sm = core.run_cycle(use_source_csv=False, poll_live=True)
        drain(core)
        out["cycle_ok"] = bool(sm.ok and sm.fatal_errors == 0)
        core.stop()
    out["cursor"] = (c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}).get("last_leader_poll_cursor_ms", {})
    per = decided(c)
    out["decided"] = {k: len(v) for k, v in per.items()}
    out["rows_total"] = sum(len(v) for v in per.values())
    out["sends"] = len(c.read_csv_rows(c.SEND_ATTEMPTS_CSV))
    out["deferral_rows"] = sorted({str(r.get("leader_fill_id")) for r in c.read_csv_rows(c.RECONCILIATION_CSV)
                                   if str(r.get("terminal_state") or r.get("status") or "").startswith("STALE_WS_SNAPSHOT")})
    print("PHASE_JSON=" + json.dumps(out))
    sys.stdout.flush()
    os._exit(0)


def run_phase(name, tmp, now):
    env = dict(os.environ, ACC_NOW=str(now), PYTHONPATH=str(HERE))
    p = subprocess.run([sys.executable, "-B", __file__, name, tmp], cwd=str(HERE), env=env, capture_output=True, text=True, timeout=240,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    line = [x for x in p.stdout.splitlines() if x.startswith("PHASE_JSON=")]
    if not line:
        raise SystemExit("phase %s failed rc=%s\n%s\n%s" % (name, p.returncode, p.stdout[-800:], p.stderr[-1500:]))
    return json.loads(line[-1][len("PHASE_JSON="):])


def main():
    tmp = tempfile.mkdtemp(prefix="stale_acc_")
    now = int(time.time() * 1000)
    results = []

    def check(name, ok, detail=""):
        results.append(bool(ok))
        print("RESULT::%s_%s%s" % (name, "PASS" if ok else "FAIL", (" | " + detail) if detail else ""))

    p1 = run_phase("p1", tmp, now)
    t0 = p1["t0"]
    check("P1_STALE_HEAD_DEFERRED", all(str(p1["status_" + w]).startswith("STALE_WS_SNAPSHOT") for w in (LEADER_A, LEADER_B)),
          "%s %s" % (p1["status_" + LEADER_A], p1["status_" + LEADER_B]))
    for w in (LEADER_A, LEADER_B):
        cur = int(p1["cursor"].get(w, 0))
        check("P1_SAVED_CURSOR_REWOUND_" + w[2:4], 0 < cur <= t0, "saved cursor %s earliest member %s" % (cur, t0))
    p2 = run_phase("p2", tmp, now)
    check("P2_CYCLE_OK", p2.get("cycle_ok"))
    missing = [i for i in p2["ids_" + LEADER_A] if not p2["decided"].get(i)]
    check("P2_EVERY_EXACT_ID_DECIDED_PROVIDER_RETAINED", not missing, "undecided=%s" % missing)
    ids_b = p2["ids_" + LEADER_B]
    check("P2_OUT_OF_RETENTION_STAYS_UNRESOLVED", all(not p2["decided"].get(i) for i in ids_b), "decided=%s" % {i: p2["decided"].get(i) for i in ids_b})
    check("P2_OUT_OF_RETENTION_VISIBLE_AS_UNRESOLVED", ids_b[0] in p2["deferral_rows"], "non-terminal deferral rows %s" % p2["deferral_rows"])
    p3 = run_phase("p3", tmp, now)
    check("P3_NO_DUPLICATE_SEND_ON_SECOND_REOPEN", p3["sends"] == p2["sends"], "sends %s -> %s | p2=%s | p3=%s" % (p2["sends"], p3["sends"], {k[-5:]: v for k, v in p2["decided"].items()}, {k[-5:]: v for k, v in p3["decided"].items()}))
    print("TOTAL=%d FAILED=%d" % (len(results), results.count(False)))
    sys.exit(1 if False in results else 0)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] in ("p1", "p2", "p3"):
        phase(sys.argv[1], sys.argv[2])
    else:
        main()
