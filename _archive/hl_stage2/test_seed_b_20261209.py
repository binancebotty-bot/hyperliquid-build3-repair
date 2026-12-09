#!/usr/bin/env python3
"""SEED-FIX-B red-first caller tests (20261209).

Seed rule (Boss ruling):
  1. PRISTINE (no persisted cursor for a leader): the leader cursor is set to now, once, persisted,
     and the engine never walks older history. Fills before enabled_at are silent.
  2. EXISTING cursor (restart after downtime): fills since the cursor replay at ANY age (unchanged).
  3. ONE cutoff: persisted once and read the same way at startup, reload and restart.
  4. The startup walk is bounded per cycle and never skips or delays a close (see R3 and the suites).

Drives the real entry point core.run_cycle(use_source_csv=False, poll_live=True).
Each scenario runs in its own interpreter so engine globals cannot leak between scenarios.
Run from _archive/hl_stage2:  python -u test_seed_b_20261209.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
FOLLOWER = "0x" + "c" * 40
LEADER_A = "0x" + "a" * 40
DAY, HOUR, MIN = 86_400_000, 3_600_000, 60_000


def emit(name, cond, detail=""):
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if detail else ""))


def build(c, now, tmp, with_cursor_ms, enabled_at_override=None, wallets=None, no_enabled_at=False,
          preserve_runtime_state=False, omit_live_start=False):
    import requests
    wallets = list(wallets) if wallets else [LEADER_A]

    def offline(*_a, **_k):
        raise RuntimeError("offline test: no network")

    requests.get = offline
    c.requests.get = offline
    c.USER_WALLET = FOLLOWER
    px = {n: 100.0 for n in ("EN01", "EN02")}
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
            wallets={w: dict(enabled=True, mode="ON", copy_mode="fixed", fixed_notional=12,
                             **({} if no_enabled_at else {"enabled_at_ms": now - 20 * DAY}))
                     for w in wallets},
        ),
    )
    if not preserve_runtime_state:
        st = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
        if not omit_live_start:
            st["live_start_ms"] = now - 40 * DAY
        else:
            st.pop("live_start_ms", None)
        if with_cursor_ms is None:
            st.pop("last_leader_poll_cursor_ms", None)  # pristine: no persisted cursor
        else:
            st["last_leader_poll_cursor_ms"] = {LEADER_A: with_cursor_ms}
        c.atomic_write_json(c.CORE_RUNTIME_STATE_FILE, st)

    calls = []

    class _Resp:
        def __init__(self, data):
            self._d = data

        def json(self):
            return self._d

    def raw(coin, dirn, age, tag):
        keys = ("coin", "px", "sz", "side", "dir", "time", "hash")
        return dict(zip(keys, (coin, "100.0", "1.0", "B", dirn, now - age, tag)))

    window = {w: [raw("EN01", "Open Long", 3 * DAY, "old3d-" + w[-4:]), raw("EN02", "Open Long", HOUR, "new1h-" + w[-4:])]
              for w in wallets}

    def fake_post(url, json=None, timeout=None, **_k):
        if (json or {}).get("type") == "userFillsByTime":
            w, s, e = json["user"], json["startTime"], json["endTime"]
            calls.append((w, int(s), int(e)))
            return _Resp([f for f in window.get(w, []) if s <= f["time"] <= e])
        raise RuntimeError("offline test: no network")

    requests.post = fake_post
    c.requests.post = fake_post
    core = c.LiveCopyCore(source_csv=tmp / "none.csv")
    core.sender._pre_send_ownership_gate = lambda intent: (True, {})
    core.async_dispatch = False
    if enabled_at_override is not None:
        core.cfg.enabled_at_ms = lambda w: enabled_at_override
    return core, calls


def drain(core, timeout=10.0):
    """Wait until the asynchronous state writer has written everything submitted by the cycle."""
    import time
    w = core.state_writer._worker
    end = time.time() + timeout
    while time.time() < end:
        with w._lock:
            if w._pending is None and w._thread is None:
                return True
        time.sleep(0.02)
    return False


def zero(c, gen, raw=None):
    """Write the explicit zero authorization (the zero-restart procedure's job, not the engine's)."""
    import json
    import time
    p = c.CORE_RUNTIME_STATE_FILE.parent / "ZERO_AUTH.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    if raw is not None:
        p.write_bytes(raw)
    else:
        gen = gen if gen and len(gen) >= 8 else (gen or "") + "-zerogen"
        state = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
        state["zero_reset_id"] = gen
        c.atomic_write_json(c.CORE_RUNTIME_STATE_FILE, state)
        marker = json.dumps({"generation_id": gen, "reset_id": gen, "written_at_ms": int(time.time() * 1000),
                             "procedure": "zero-restart"}).encode("utf-8")
        temp = p.with_suffix(".json.tmp")
        temp.write_bytes(marker)
        os.replace(temp, p)
    return p


def persisted_cursor(c):
    st = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
    return int(((st.get("last_leader_poll_cursor_ms") or {}).get(LEADER_A)) or 0)


def env_setup(tmp):
    os.environ["HL_LIVE_AUDIT_DIR"] = str(tmp)
    os.environ["HL_LIVE_CONFIG_FILE"] = str(tmp / "live_config.json")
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


def scenario(name):
    print(sys.version, flush=True)
    tmp = Path(tempfile.mkdtemp(prefix="seedb_"))
    env_setup(tmp)
    import HL_Live_Copy_Service_Core as c
    now = c.utc_now_ms()
    zero(c, "gen-" + name)  # explicit zero authorization for the pristine scenarios
    if name == "P1":
        # PRISTINE start: no persisted cursor. The 3-day-old fill predates the engine start: never read.
        core, calls = build(c, now, tmp, with_cursor_ms=None)
        cutoff = c.copy_cutoff_ms(LEADER_A)
        emit("P1_CUTOFF_DURABLE_BEFORE_INGRESS", now - 5 * MIN <= cutoff <= now + 5 * MIN,
             "cutoff_minus_now_s=%s" % ((cutoff - now) // 1000))
        core.run_cycle(use_source_csv=False, poll_live=True)
        a = [x for x in calls if x[0] == LEADER_A]
        walked = any(s < now - 5 * MIN for (_w, s, _e) in a)
        emit("P1_PRISTINE_NO_HISTORY_WALK", not walked,
             "A_start_s_before_now=%s" % [(now - s) // 1000 for (_w, s, _e) in a])
        cur = persisted_cursor(c)
        emit("P1_PRISTINE_CURSOR_SEEDED_AT_NOW", now - 5 * MIN <= cur <= now + 5 * MIN,
             "cursor_minus_now_s=%s" % ((cur - now) // 1000 if cur else None))
    elif name == "P2":
        # MUTATION CHECK: the pristine path must not use enabled_at as its backfill anchor. Moving
        # enabled_at 10 days back must not make the engine walk history.
        core, calls = build(c, now, tmp, with_cursor_ms=None, enabled_at_override=now - 10 * DAY)
        core.run_cycle(use_source_csv=False, poll_live=True)
        a = [x for x in calls if x[0] == LEADER_A]
        walked = any(s < now - 5 * MIN for (_w, s, _e) in a)
        emit("P2_MUTATION_ENABLED_AT_ANCHOR_IGNORED", not walked,
             "A_start_s_before_now=%s" % [(now - s) // 1000 for (_w, s, _e) in a])
    elif name == "R3":
        # EXISTING cursor replays at ANY age: cursor 10 days back, the 3-day-old fill must be read.
        core, calls = build(c, now, tmp, with_cursor_ms=now - 10 * DAY)
        core.run_cycle(use_source_csv=False, poll_live=True)
        a = [x for x in calls if x[0] == LEADER_A]
        oldest = min((s for (_w, s, _e) in a), default=None)
        emit("R3_EXISTING_CURSOR_REPLAYS_ANY_AGE", oldest is not None and oldest <= now - 10 * DAY + MIN,
             "oldest_start_days_ago=%s" % (round((now - oldest) / DAY, 3) if oldest else None))


def scenario_extra(name):
    print(sys.version, flush=True)
    import json
    tmp = Path(sys.argv[3]) if len(sys.argv) > 3 else Path(tempfile.mkdtemp(prefix="seedb_x_"))
    env_setup(tmp)
    import HL_Live_Copy_Service_Core as c
    now = c.utc_now_ms()
    nine = ["0x" + format(i, "x") * 40 for i in range(1, 10)]
    if name == "N9":
        zero(c, "gen-N9")
        # Real nine-wallet pristine start, no enabled_at anywhere in config. Every leader gets a seeded cutoff
        # at ~now and reads no history.
        core, calls = build(c, now, tmp, with_cursor_ms=None, wallets=nine, no_enabled_at=True)
        core.run_cycle(use_source_csv=False, poll_live=True)
        walked = [x for x in calls if x[1] < now - 5 * MIN]
        st = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
        cur = (st.get("last_leader_poll_cursor_ms") or {})
        seeded = all(now - 5 * MIN <= int(cur.get(w.lower(), 0)) <= now + 5 * MIN for w in nine)
        emit("N9_PRISTINE_NINE_WALLETS_SEEDED_NO_HISTORY", not walked and seeded,
             "walked=%d seeded=%d/9" % (len(walked), sum(1 for w in nine if int(cur.get(w.lower(), 0) or 0) > 0)))
    elif name == "NOMARK":
        # No ZERO_AUTH.json and no saved state: fail loud. Nothing is read and nothing is seeded.
        cc = c
        p = cc.CORE_RUNTIME_STATE_FILE.parent / "ZERO_AUTH.json"
        if p.exists():
            p.unlink()
        core, calls = build(c, now, tmp, with_cursor_ms=None, omit_live_start=True)
        cc.CORE_RUNTIME_STATE_FILE.parent.joinpath("ZERO_AUTH.json").unlink(missing_ok=True)
        core.run_cycle(use_source_csv=False, poll_live=True)
        emit("NOMARK_EMPTY_STATE_FAILS_LOUD_NO_READ", not calls and persisted_cursor(c) == 0,
             "calls=%d cursor=%s" % (len(calls), persisted_cursor(c)))
    elif name == "CONSUMED":
        # The marker is consumed once. With the same generation, a later empty state must not seed again.
        # Through the REAL writers only: no hand-written consumed key. The consume happens in the first cycle;
        # normal cycle writes run after it; then the cursor is lost and the next cycle must not seed again.
        zero(c, "gen-CONSUMED-1")
        core, calls = build(c, now, tmp, with_cursor_ms=None)
        core.run_cycle(use_source_csv=False, poll_live=True)
        first = persisted_cursor(c)
        drain(core)
        core.run_cycle(use_source_csv=False, poll_live=True)  # normal writers run after the consume
        drain(core)
        consumed_after_writes = (c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}).get("zero_generation_consumed")
        st = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
        st.pop("last_leader_poll_cursor_ms", None)  # the cursor is lost; the consumed generation must remain
        c.atomic_write_json(c.CORE_RUNTIME_STATE_FILE, st)
        core2, calls2 = build(c, now + 10 * MIN, tmp, with_cursor_ms=None)
        core2.run_cycle(use_source_csv=False, poll_live=True)
        drain(core2)
        a2 = [x for x in calls2 if x[0] == LEADER_A]
        emit("CONSUMED_SURVIVES_WRITERS_RESTART_USES_SAME_CUTOFF",
             consumed_after_writes == "gen-CONSUMED-1" and bool(a2) and
             abs(a2[0][1] - (first - c.LEADER_POLL_OVERLAP_MS)) < 5 * MIN,
             "consumed_after_writes=%s second_start_delta_ms=%s cursor_after=%s" %
             (consumed_after_writes, a2[0][1] - first if a2 else None, persisted_cursor(c)))
    elif name == "BADSHAPE":
        # A marker with the wrong shape (short id, wrong procedure) is fatal for the poll: nothing read or written.
        bad = json.dumps({"generation_id": "x", "written_at_ms": 1, "procedure": "manual"}).encode()
        zero(c, None, raw=bad)
        core, calls = build(c, now, tmp, with_cursor_ms=None)
        zero(c, None, raw=bad)
        summary = core.run_cycle(use_source_csv=False, poll_live=True)
        drain(core)
        after = c.CORE_RUNTIME_STATE_FILE.parent.joinpath("ZERO_AUTH.json").read_bytes()
        emit("BADSHAPE_MARKER_REJECTED_NO_READ", not calls and after == bad and persisted_cursor(c) == 0
             and summary.poll_loop_status == "ZERO_AUTH_UNREADABLE",
             "calls=%d cursor=%s status=%s" % (len(calls), persisted_cursor(c), summary.poll_loop_status))
    elif name == "BADMARK":
        # A corrupt ZERO_AUTH.json is fatal for the poll: never treated as empty, nothing read, nothing written.
        bad = b"{broken"
        zero(c, None, raw=bad)
        core, calls = build(c, now, tmp, with_cursor_ms=None)
        zero(c, None, raw=bad)  # build() does not touch the marker; rewrite to be explicit
        summary = core.run_cycle(use_source_csv=False, poll_live=True)
        after = c.CORE_RUNTIME_STATE_FILE.parent.joinpath("ZERO_AUTH.json").read_bytes()
        emit("BADMARK_FATAL_NO_READ_NO_OVERWRITE", not calls and after == bad
             and summary.poll_loop_status == "ZERO_AUTH_UNREADABLE",
             "calls=%d marker_unchanged=%s status=%s" % (len(calls), after == bad, summary.poll_loop_status))
    elif name == "CORRUPT":
        # Constructor validation must fail before service-state fallback can permit startup.
        bad = b"{not json"
        import HL_Live_Copy_Service_Core as cc
        cc.CORE_RUNTIME_STATE_FILE.write_bytes(bad)
        rejected = False
        try:
            c.LiveCopyCore(source_csv=tmp / "none.csv")
        except RuntimeError as exc:
            rejected = "STATE_UNREADABLE" in str(exc)
        after = cc.CORE_RUNTIME_STATE_FILE.read_bytes()
        emit("CORRUPT_CONSTRUCTOR_REJECTED_NO_OVERWRITE", rejected and after == bad,
             "rejected=%s bytes_unchanged=%s" % (rejected, after == bad))
    elif name == "RESTART":
        # Rule 3: one cutoff persisted once. A second process after a later time must read the SAME cutoff,
        # never reseed to its own now.
        zero(c, "gen-RESTART")
        core, calls = build(c, now, tmp, with_cursor_ms=None)
        core.run_cycle(use_source_csv=False, poll_live=True)
        first = persisted_cursor(c)
        later = c.utc_now_ms() + 5 * MIN
        core2, calls2 = build(c, later, tmp, with_cursor_ms=None)  # build() wipes the cursor: restore it below
        st = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
        st["last_leader_poll_cursor_ms"] = {LEADER_A: first}
        c.atomic_write_json(c.CORE_RUNTIME_STATE_FILE, st)
        core2.run_cycle(use_source_csv=False, poll_live=True)
        after = persisted_cursor(c)
        a2 = [x for x in calls2 if x[0] == LEADER_A]
        # The second run must read from the persisted first cutoff (start <= first), not reseed to its own now.
        # The cursor then advances by normal successful polls, so after >= first is the correct condition.
        emit("RESTART_CUTOFF_PERSISTED_ONCE", after >= first and bool(a2) and min(s for (_w, s, _e) in a2) <= first,
             "first_minus_now_s=%s after_minus_first_ms=%s" % ((first - now) // 1000, after - first))
    elif name == "CRASH_SEED":
        zero(c, "gen-process-crash")
        core, _calls = build(c, now, tmp, with_cursor_ms=None)
        core.run_cycle(use_source_csv=False, poll_live=True)
        first = persisted_cursor(c)
        drain(core)
        before = c.CORE_RUNTIME_STATE_FILE.read_bytes()
        drain(core)
        after = c.CORE_RUNTIME_STATE_FILE.read_bytes()
        print("BYTE_COMPARE_AFTER_DRAIN_%s" % ("PASS" if before == after else "FAIL"), flush=True)
        print("CRASH_SEED_CUTOFF=%d" % first, flush=True)
        os._exit(31)  # abrupt process termination after durable seed/cursor commit
    elif name.startswith("CRASH_RESTART:"):
        first = int(name.split(":", 1)[1])
        core, calls = build(c, now, tmp, with_cursor_ms=None, preserve_runtime_state=True)
        core.run_cycle(use_source_csv=False, poll_live=True)
        a = [x for x in calls if x[0] == LEADER_A]
        seed_cutoff = int((((c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}).get("seed") or {}).get("cutoff_ms") or {}).get(LEADER_A, 0))
        emit("PROCESS_CRASH_RESTART_USES_DURABLE_CUTOFF",
             bool(a) and seed_cutoff == first and a[0][1] <= first and a[0][1] >= first - c.LEADER_POLL_OVERLAP_MS - 5 * MIN,
             "saved_cutoff=%d poll_start=%s" % (seed_cutoff, a[0][1] if a else None))


def main():
    print(sys.version, flush=True)
    if "--scenario" in sys.argv:
        arg = sys.argv[sys.argv.index("--scenario") + 1]
        if arg in ("N9", "CORRUPT", "RESTART", "NOMARK", "CONSUMED", "BADMARK", "BADSHAPE", "CRASH_SEED") or arg.startswith("CRASH_RESTART:"):
            scenario_extra(arg)
        else:
            scenario(arg)
        return 0
    results = []
    for name in ("P1", "P2", "R3", "N9", "CORRUPT", "RESTART", "NOMARK", "CONSUMED", "BADMARK", "BADSHAPE"):
        p = subprocess.run([sys.executable, "-u", __file__, "--scenario", name],
                           capture_output=True, text=True, timeout=600)
        lines = [ln for ln in (p.stdout or "").splitlines() if ln.startswith("RESULT::")]
        if not lines:
            lines = ["RESULT::%s_FAIL | no result rc=%s stderr_tail=%s" % (name, p.returncode, (p.stderr or "")[-300:])]
        for ln in lines:
            print(ln)
            results.append("_PASS" in ln)
    crash_dir = Path(tempfile.mkdtemp(prefix="seedb_crash_"))
    crash_env = dict(os.environ, HL_LIVE_AUDIT_DIR=str(crash_dir), HL_LIVE_WS_ENABLED="0",
                     HL_LIVE_MOCK_SEND="1", HL_LIVE_SCOPE_SWEEP_THREAD="0", HL_LIVE_PREWARM_SYMBOL_META="0",
                     HL_LIVE_PREWARM_SDK_CLIENT="0", HL_LIVE_LEADER_POLL_INTERVAL_SEC="0",
                     HL_LIVE_MIDS_CACHE_TTL_SEC="-1", HL_LIVE_LIQ_PARITY="0", HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS="0",
                     HL_LIVE_ENV_FILE="/nonexistent")
    seed_proc = subprocess.run([sys.executable, "-u", __file__, "--scenario", "CRASH_SEED", str(crash_dir)],
                               capture_output=True, text=True, timeout=600, env=crash_env)
    cutoff = ""
    for line in (seed_proc.stdout or "").splitlines():
        if line.startswith("BYTE_COMPARE_AFTER_DRAIN_"):
            print(line)
            results.append(line.endswith("PASS"))
        if line.startswith("CRASH_SEED_CUTOFF="):
            cutoff = line.split("=", 1)[1]
    crashed = seed_proc.returncode == 31 and bool(cutoff)
    print("PROCESS_CRASH_EXIT_%s" % ("PASS" if crashed else "FAIL"), "rc=%s" % seed_proc.returncode)
    results.append(crashed)
    if crashed:
        restart_proc = subprocess.run([sys.executable, "-u", __file__, "--scenario", "CRASH_RESTART:" + cutoff, str(crash_dir)],
                                     capture_output=True, text=True, timeout=600, env=crash_env)
        lines = [ln for ln in (restart_proc.stdout or "").splitlines() if ln.startswith("RESULT::")]
        for line in lines:
            print(line)
            results.append("_PASS" in line)
    print("TOTAL=%d FAILED=%d" % (len(results), results.count(False)))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
