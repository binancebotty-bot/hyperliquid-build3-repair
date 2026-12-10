#!/usr/bin/env python3
"""A deferred copy fill must remain inside the next copy poll's read window."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if (detail and not cond) else ""))


def main():
    tmp = Path(tempfile.mkdtemp(prefix="copycursor_"))
    cfg_path = Path(os.environ.get("HL_LIVE_CONFIG_FILE") or (tmp / "live_config.json"))  # standalone run: own config file
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    config = {"auto_send_enabled": False, "global_controls": {}, "wallets": {}}
    cfg_path.write_text(json.dumps(config), encoding="utf-8")
    os.environ.update({
        "HL_LIVE_AUDIT_DIR": str(tmp),
        "HL_LIVE_CONFIG_FILE": str(cfg_path),
        "HL_LEADER_NETWORK": "testnet",
        "HL_FOLLOWER_NETWORK": "testnet",
        "HL_LIVE_ENV_FILE": str(tmp / "none.env"),
        "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
        "HL_LIVE_HOT_SEND_WORKERS": "1",
        "HL_LIVE_COPY_FILL_UNKNOWN_OID_GRACE_MS": "60000",
        "HL_LIVE_COPY_POLL_HOT_OVERLAP_MS": "2000",
        "HL_LIVE_SNAPSHOT_REFRESH_INTERVAL_SEC": "999999",
    })
    import HL_Live_Copy_Service_Core as c

    c.LIVE_CONFIG_FILE = cfg_path
    core = c.LiveCopyCore(source_csv=tmp / "none.csv")
    core._hot_stop_event.set()
    for worker in core._hot_threads:
        worker.join(timeout=2)
    core._last_copy_sweep = time.monotonic()
    core.dedupe.copy_account_baseline_set = True
    now = c.utc_now_ms()
    fill_ms = now - 10000
    starts = []

    class FakeCopyIngestor:
        def poll_copy_account_fills(self, _wallet, start_ms, _end_ms=None, **_kwargs):
            starts.append(start_ms)
            if len(starts) == 1:
                return ([{"copy_fill_id": "deferred-fill", "coin": "ETH", "side": "BUY",
                          "price": "1000", "size": "0.01", "timestamp_ms": fill_ms}], "COPY_ACCOUNT_POLLED")
            return ([], "COPY_ACCOUNT_POLLED")

    core.copy_ingestor = FakeCopyIngestor()
    c.update_xyz_position_state_from_fills = lambda *_args: None
    c.utc_now_ms = lambda: now
    c.atomic_write_json(c.COPY_POLL_STATE_FILE, {"last_copy_poll_ms": now - 30000,
                                                  "last_exchange_snapshot_refresh_ms": now})
    try:
        core._copy_poll_once(c.CycleSummary(), hot=True)
        saved_cursor = c.copy_cursor_ms()
        core._copy_poll_once(c.CycleSummary(), hot=True)
        check("deferred_fill_replayed", len(starts) == 2 and starts[1] <= fill_ms,
              "fill_ms=%d second_start=%s saved_cursor=%d" % (fill_ms, starts[1] if len(starts) > 1 else None, saved_cursor))
    finally:
        core.stop()
    failed = [name for name, ok in RESULTS if not ok]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
