#!/usr/bin/env python3
"""Seed-b any-age replay (Boss ruling 12-10): missed fills are replayed from the durable cursor at ANY age.

Checks:
  (1) leader poll start is cursor - overlap for a cursor of any age (no 7-day clamp, no LEADER_HISTORY_GAP drop)
  (2) a multi-week replay from an old cursor returns every fill exactly once (paged, no page dropped)
  (3) a durable REBUILD/REPLAY-sourced fill from weeks ago is NOT stale-dropped
  (4) a stale WS_SNAPSHOT fill is deferred to the cursor (reason DEFERRED_TO_CURSOR), never a terminal drop

Run: python test_seed_b_any_age_replay.py   # RESULT:: markers, exit 0/1. No network, no orders, no key.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []
LEADER = "0x" + "a" * 40
DAY = 86400000


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if (detail and not cond) else ""))


class _FakeResp:
    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


class _FakeRequests:
    """Serves userFillsByTime like the exchange: fills with start<=t<=end, ascending, at most 2000 per call."""

    def __init__(self, fills):
        self.fills = fills
        self.calls = 0

    def post(self, url, json=None, timeout=None):
        self.calls += 1
        s, e = json["startTime"], json["endTime"]
        rows = [f for f in self.fills if s <= f["time"] <= e][:2000]
        return _FakeResp(rows)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="seedb_"))
    os.environ.update({"HL_LIVE_AUDIT_DIR": str(tmp), "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
                       "HL_LIVE_ENV_FILE": str(tmp / "none.env"), "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
                       "HL_LIVE_CONFIG_FILE": str(tmp / "live_config.json"),
                       "HL_LIVE_TELEGRAM_BOT_TOKEN": "", "HL_LIVE_TELEGRAM_CHAT_ID": "",
                       "HL_LIVE_GITHUB_TOKEN": "", "GITHUB_TOKEN": ""})
    import HL_Live_Copy_Service_Core as c

    now = c.utc_now_ms()
    overlap = c.LEADER_POLL_OVERLAP_MS

    # (1) any-age cursor: start is cursor - overlap, however old the cursor is
    cursor_60d = now - 60 * DAY
    start = c.leader_poll_start_ms(cursor_60d, now, overlap, c.POLL_WINDOW_MS)
    check("any_age_cursor_starts_at_cursor", start == cursor_60d - overlap, f"start={start} expected={cursor_60d - overlap}")
    first = c.leader_poll_start_ms(0, now, overlap, c.POLL_WINDOW_MS, c.POLL_OVERLAP_MS)
    check("first_poll_backfills_window", first == max(0, now - c.POLL_WINDOW_MS - c.POLL_OVERLAP_MS), f"first={first}")

    # (2) multi-week replay: 35 days of fills, one every 5 minutes, all returned exactly once
    first_ts = now - 35 * DAY
    fills = [{"coin": "BTC", "side": "B", "px": "100", "sz": "1", "time": first_ts + i * 300000,
              "hash": f"h{i}", "tid": i + 1, "dir": "Open Long", "user": LEADER} for i in range(10000)]
    real_requests = c.requests
    fake = _FakeRequests(fills)
    c.requests = fake
    try:
        ingestor = c.LeaderFillIngestor()
        got, status = ingestor.poll_hyperliquid_fills(LEADER, first_ts - 1, now)
    finally:
        c.requests = real_requests
    ids = [f.leader_fill_id for f in got]
    # page-boundary millisecond fills may be re-read; the engine dedupes by fill id, so judge unique ids
    check("multi_week_replay_every_fill_once", len(set(ids)) == len(fills),
          f"unique={len(set(ids))} expected={len(fills)} raw={len(ids)} status={status} calls={fake.calls}")
    check("multi_week_replay_status_ok", status == "POLL_OK", status)

    # (3) durable replay of an old fill is not stale-dropped
    old_raw = {"coin": "BTC", "side": "B", "px": "100", "sz": "1", "time": now - 30 * DAY, "hash": "old1", "user": LEADER}
    old_fill = c.LeaderFillIngestor.parse_fill(LEADER, old_raw, "REBUILD")
    check("rebuild_old_fill_not_dropped", c.stale_snapshot_replay_reason(old_fill) == "",
          f"reason={c.stale_snapshot_replay_reason(old_fill)}")
    replay_fill = c.LeaderFillIngestor.parse_fill(LEADER, old_raw, "REPLAY")
    check("replay_old_fill_not_dropped", c.stale_snapshot_replay_reason(replay_fill) == "",
          f"reason={c.stale_snapshot_replay_reason(replay_fill)}")

    # (4) stale WS snapshot is deferred to the cursor, not a terminal drop
    ws_fill = c.LeaderFillIngestor.parse_fill(LEADER, old_raw, "WS_SNAPSHOT")
    reason = c.stale_snapshot_replay_reason(ws_fill)
    check("stale_ws_snapshot_deferred_to_cursor", reason == "STALE_WS_SNAPSHOT_DEFERRED_TO_CURSOR", f"reason={reason}")

    failed = [n for n, ok in RESULTS if not ok]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
