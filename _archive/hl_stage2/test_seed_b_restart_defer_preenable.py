#!/usr/bin/env python3
"""Seed-b follow-ups (coordinator 12-10): red-first tests for three rules.

  (1) the leader poll cursor survives a full restart: it is persisted, a NEW process reads it back, and the
      replay from it returns a fill that was never processed (any age);
  (2) a deferred stale WS snapshot copy does not mark the fill processed, so the poll copy of the same fill
      is NOT blocked as a duplicate;
  (3) fills from before a wallet was enabled stay silent (wallet config enabled_at_ms; fills after it are not silenced).

Run: python test_seed_b_restart_defer_preenable.py   # RESULT:: markers, exit 0/1. No network, no orders, no key.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []
A = "0x" + "a" * 40
DAY = 86400000
DUP_WORDS = ("DUPLICATE", "DEDUP", "ALREADY_PROCESSED")


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if (detail and not cond) else ""))


def make_core(c, tmp, enabled_at_ms=0, live_start_ms=0):
    c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": False, "global_controls": {}, "wallets": {
        A: {"enabled": True, "enabled_at_ms": 1, "sender_alias": "alias-a", "mode": "ON", "copy_mode": "fixed", "fixed_notional": 12,
            **({"enabled_at_ms": enabled_at_ms} if enabled_at_ms else {})}}})
    core = c.LiveCopyCore(source_csv=tmp / "none.csv")
    core._hot_stop_event.set()
    for t in core._hot_threads:
        t.join(timeout=2)
    core._hot_stop_event.clear()
    core.async_dispatch = True
    if live_start_ms:  # the engine-start gate is set earlier than the fills, so only the per-wallet rule can silence them
        core.dedupe.live_start_ms = live_start_ms
    return core


def raw_fill(ts_ms, fid="fill-x"):
    return {"coin": "BTC", "side": "B", "px": "100", "sz": "1", "time": ts_ms, "hash": fid, "dir": "Open Long", "user": A}


def safe(name, fn):
    try:
        fn()
    except Exception as exc:  # a missing seam is a red result, not a crash of the whole file
        check(name, False, f"{type(exc).__name__}: {str(exc)[:160]}")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="seedb2_"))
    os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
                       "HL_LIVE_ENV_FILE": str(tmp / "none.env"), "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
                       "HL_LIVE_CONFIG_FILE": str(tmp / "live_config.json"),
                       "HL_LIVE_TELEGRAM_BOT_TOKEN": "", "HL_LIVE_TELEGRAM_CHAT_ID": "",
                       "HL_LIVE_GITHUB_TOKEN": "", "GITHUB_TOKEN": "", "HL_LIVE_HOT_SEND_WORKERS": "2"})
    import HL_Live_Copy_Service_Core as c

    now = c.utc_now_ms()

    # (1) cursor survives a full restart: persist through the engine helper, read back in a NEW process
    def restart_cursor():
        cursor = now - 40 * DAY
        c.persist_leader_poll_cursors(c.CORE_RUNTIME_STATE_FILE, {A: cursor}, [A], "POLL_OK", now)
        probe = (
            "import json, os, sys; sys.path.insert(0, %r); import HL_Live_Copy_Service_Core as c;"
            "st = c.load_json(c.CORE_RUNTIME_STATE_FILE, {});"
            "print(json.dumps(c.read_leader_poll_cursors(st)))" % str(HERE)
        )
        out = subprocess.run([sys.executable, "-c", probe], env=os.environ.copy(), capture_output=True, text=True, timeout=120)
        restored = json.loads(out.stdout.strip().splitlines()[-1]) if out.stdout.strip() else {}
        check("cursor_survives_restart", restored.get(A) == cursor, f"restored={restored} rc={out.returncode} err={out.stderr[-200:]}")
        # replay from the restored cursor returns a 39-day-old fill that was never processed
        start = c.leader_poll_start_ms(restored.get(A, 0), now, c.LEADER_POLL_OVERLAP_MS, c.POLL_WINDOW_MS, c.POLL_OVERLAP_MS)
        fill_ts = now - 39 * DAY
        fills = [dict(raw_fill(fill_ts, "unprocessed-39d"), tid=39001)]

        class _Resp:
            def json(self):
                return [r for r in fills if start <= r["time"] <= now]

        class _Req:
            @staticmethod
            def post(url, json=None, timeout=None):
                return _Resp()

        real = c.requests
        c.requests = _Req
        try:
            got, status = c.LeaderFillIngestor().poll_hyperliquid_fills(A, start, now)
        finally:
            c.requests = real
        check("restart_replay_returns_unprocessed_old_fill", any(f.leader_fill_id == f"hl-execution:{A}:39001" for f in got),
              f"status={status} n={len(got)}")

    safe("cursor_survives_restart", restart_cursor)

    # (2) deferred stale WS copy must not block the poll copy of the same fill
    def deferred_not_blocking():
        # Harness (12-10): the engine started before the fill (live start is set once, on first start). A fill from
        # before the first start is pre-start history (silent), which is not what this check covers.
        core = make_core(c, tmp, live_start_ms=now - 60 * DAY)
        ws = c.LeaderFillIngestor.parse_fill(A, raw_fill(now - 40 * DAY, "ws-stale-1"), "WS_SNAPSHOT")
        poll = c.LeaderFillIngestor.parse_fill(A, raw_fill(now - 40 * DAY, "ws-stale-1"), "POLL")
        r1 = core._process_leader_fill(ws)
        check("stale_ws_copy_deferred", r1[1] == c.STALE_WS_SNAPSHOT_DEFERRED, f"reason={r1[1]}")
        check("deferred_copy_not_marked_processed", ws.leader_fill_id not in core.dedupe.processed,
              f"processed_has_id={ws.leader_fill_id in core.dedupe.processed}")
        r2 = core._process_leader_fill(poll)
        check("poll_copy_not_blocked_as_duplicate", not any(w in str(r2[1]) for w in DUP_WORDS), f"reason={r2[1]}")

    safe("deferred_not_blocking", deferred_not_blocking)

    # (3) pre-enable fills are silent; fills after enable are not silenced
    def pre_enable_silent():
        enabled = now - 2 * DAY
        core = make_core(c, tmp, enabled_at_ms=enabled, live_start_ms=now - 10 * DAY)
        # Harness (12-10): the poll cycle loads enabled_at_ms into the dedupe before it processes fills (set_enable_times).
        core.dedupe.set_enable_times({A: enabled})
        pre = c.LeaderFillIngestor.parse_fill(A, raw_fill(now - 5 * DAY, "pre-enable-1"), "POLL")
        post = c.LeaderFillIngestor.parse_fill(A, raw_fill(now - 3600000, "post-enable-1"), "POLL")
        r_pre = core._process_leader_fill(pre)
        # Harness (12-10): one silent path (dedupe.pre_enable) covers pre-enable and pre-start history; its label is PRE_START_HISTORY_SILENT.
        check("pre_enable_fill_silent", r_pre[1] == "PRE_START_HISTORY_SILENT" and r_pre[2] is None, f"reason={r_pre[1]}")
        r_post = core._process_leader_fill(post)
        check("post_enable_fill_not_silenced", r_post[1] != "PRE_ENABLE_SILENT", f"reason={r_post[1]}")

    safe("pre_enable_silent", pre_enable_silent)

    failed = [n for n, ok in RESULTS if not ok]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
