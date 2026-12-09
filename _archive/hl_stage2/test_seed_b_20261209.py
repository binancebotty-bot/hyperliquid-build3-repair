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


def build(c, now, tmp, with_cursor_ms, enabled_at_override=None):
    import requests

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
            wallets={LEADER_A: dict(enabled=True, mode="ON", copy_mode="fixed", fixed_notional=12)},
        ),
    )
    st = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
    st["live_start_ms"] = now - 40 * DAY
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

    window = {LEADER_A: [raw("EN01", "Open Long", 3 * DAY, "old3d"), raw("EN02", "Open Long", HOUR, "new1h")]}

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


def persisted_cursor(c):
    st = c.load_json(c.CORE_RUNTIME_STATE_FILE, {}) or {}
    return int(((st.get("last_leader_poll_cursor_ms") or {}).get(LEADER_A)) or 0)


def env_setup(tmp):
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


def scenario(name):
    import HL_Live_Copy_Service_Core as c

    tmp = Path(tempfile.mkdtemp(prefix="seedb_"))
    env_setup(tmp)
    now = c.utc_now_ms()
    if name == "P1":
        # PRISTINE start: no persisted cursor. The 3-day-old fill predates the engine start: never read.
        core, calls = build(c, now, tmp, with_cursor_ms=None)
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
        # EXISTING cursor replays at ANY age: cursor 6 days back, the 3-day-old fill must be read.
        core, calls = build(c, now, tmp, with_cursor_ms=now - 6 * DAY)
        core.run_cycle(use_source_csv=False, poll_live=True)
        a = [x for x in calls if x[0] == LEADER_A]
        oldest = min((s for (_w, s, _e) in a), default=None)
        emit("R3_EXISTING_CURSOR_REPLAYS_ANY_AGE", oldest is not None and oldest <= now - 6 * DAY + MIN,
             "oldest_start_days_ago=%s" % (round((now - oldest) / DAY, 3) if oldest else None))


def main():
    if "--scenario" in sys.argv:
        scenario(sys.argv[sys.argv.index("--scenario") + 1])
        return 0
    results = []
    for name in ("P1", "P2", "R3"):
        p = subprocess.run([sys.executable, "-u", __file__, "--scenario", name],
                           capture_output=True, text=True, timeout=600)
        lines = [ln for ln in (p.stdout or "").splitlines() if ln.startswith("RESULT::")]
        if not lines:
            lines = ["RESULT::%s_FAIL | no result rc=%s stderr_tail=%s" % (name, p.returncode, (p.stderr or "")[-300:])]
        for ln in lines:
            print(ln)
            results.append("_PASS" in ln)
    print("TOTAL=%d FAILED=%d" % (len(results), results.count(False)))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
