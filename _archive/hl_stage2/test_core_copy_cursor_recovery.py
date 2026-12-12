#!/usr/bin/env python3
"""A deferred copy fill must remain inside the next copy poll's read window."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if (detail and not cond) else ""))


def main():
    # This marker is not a sandbox: the executor must supply external
    # filesystem/network confinement and a fresh credential-free process.
    if os.environ.get("COPY_CURSOR_OFFLINE_SANDBOX") != "1":
        raise RuntimeError("requires externally confined offline execution")
    if "HL_Live_Copy_Service_Core" in sys.modules:
        raise RuntimeError("requires a fresh Core import")
    with tempfile.TemporaryDirectory(prefix="copycursor_") as directory:
        tmp = Path(directory).resolve()
        cfg_path = tmp / "live_config.json"
        config = {"auto_send_enabled": False, "global_controls": {}, "wallets": {}}
        cfg_path.write_text(json.dumps(config), encoding="utf-8")
        env = {
            "HL_LIVE_AUDIT_DIR": str(tmp / "audit"),
            "HL_LIVE_CONFIG_FILE": str(cfg_path),
            "HL_LIVE_SOURCE_FILLS": str(tmp / "none.csv"),
            "HL_LEADER_NETWORK": "testnet",
            "HL_FOLLOWER_NETWORK": "testnet",
            "HL_LIVE_ENV_FILE": str(tmp / "none.env"),
            "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
            "HL_LIVE_COPY_FILL_UNKNOWN_OID_GRACE_MS": "60000",
            "HL_LIVE_COPY_POLL_HOT_OVERLAP_MS": "2000",
            "HL_LIVE_SNAPSHOT_REFRESH_INTERVAL_SEC": "999999",
        }
        with patch.dict(os.environ, env, clear=True), patch.object(
                threading.Thread, "start", side_effect=AssertionError("unexpected worker start")) as start_worker:
            import HL_Live_Copy_Service_Core as c

            _witness(c, tmp, cfg_path)
            start_worker.assert_not_called()
    failed = [name for name, ok in RESULTS if not ok]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
    sys.exit(1 if failed else 0)


def _witness(c, tmp, cfg_path):
    # Do not invoke LiveCopyCore.__init__ or stop: those own real worker
    # and sender lifecycles. Only the dependencies of the hot poll are built.
    for actual, expected in (
            (c.LIVE_CONFIG_FILE, cfg_path),
            (c.AUDIT_DIR, tmp / "audit"),
            (c.COPY_POLL_STATE_FILE, tmp / "audit" / "copy_poll_state.json"),
            (c.CORE_RUNTIME_STATE_FILE, tmp / "audit" / "clean_core_runtime_state.json"),
            (c.MANUAL_LIVE_POSITIONS_FILE, tmp / "audit" / "manual_live_positions.json"),
            (c.RAW_LEADER_FILLS_CSV, tmp / "none.csv")):
        if actual.resolve() != expected.resolve():
            raise AssertionError("unexpected fixture path: %s" % actual)
    c.ensure_dirs()
    core = object.__new__(c.LiveCopyCore)
    core.ledger = c.ManualLedger()
    core.audit = c.AuditLogWriter()
    core.dedupe = c.DedupeStore({}, state_dir=c.CORE_RUNTIME_STATE_FILE.parent)
    if core.dedupe.dedupe_load_failed:
        raise AssertionError("disposable dedupe store failed to load")
    core.matcher = c.CopyFillMatcher(core.ledger, core.audit)
    core.matcher.on_complete = core.dedupe.confirm_copy
    core.matcher.on_retry = core.dedupe.release_copy
    core.intents_by_id = {}
    core._send_lock = c.TimedLock()
    core._copy_ingest_lock = threading.RLock()
    core._snapshot_lock = threading.Lock()
    core._last_copy_sweep = time.monotonic()
    core.dedupe.copy_account_baseline_set = True
    core.reconciler = SimpleNamespace(fetch_snapshot=Mock(
        side_effect=AssertionError("unexpected snapshot refresh")))
    now = c.utc_now_ms()
    fill_ms = now - 10000
    starts = []
    raw = {"copy_fill_id": "deferred-fill", "coin": "ETH", "side": "BUY",
           "price": "1000", "size": "0.01", "timestamp_ms": fill_ms}
    fid = c.CopyAccountIngestor.copy_fill_id(raw)

    class FakeCopyIngestor:
        def poll_copy_account_fills(self, _wallet, start_ms, _end_ms=None, **_kwargs):
            starts.append(start_ms)
            return ([dict(raw)] if len(starts) == 1 else [], "COPY_ACCOUNT_POLLED")

    core.copy_ingestor = FakeCopyIngestor()
    # Preserve the original fixture's XYZ side-effect seam, not the poll,
    # cursor, dedupe, matcher, or persistence APIs under test.
    with patch.object(c, "update_xyz_position_state_from_fills", return_value=None), \
            patch.object(c, "utc_now_ms", return_value=now):
        c.atomic_write_json(c.COPY_POLL_STATE_FILE, {"last_copy_poll_ms": now - 30000,
                                                      "last_exchange_snapshot_refresh_ms": now})
        first = core._copy_poll_once(c.CycleSummary(), hot=True)
        saved_cursor = c.copy_cursor_ms()
        first_state = c.load_json(c.COPY_POLL_STATE_FILE, {})
        second = core._copy_poll_once(c.CycleSummary(), hot=True)
        second_state = c.load_json(c.COPY_POLL_STATE_FILE, {})
    check("deferred_fill_replayed", len(starts) == 2 and starts[1] <= fill_ms,
          "fill_ms=%d second_start=%s saved_cursor=%d" % (fill_ms, starts[1] if len(starts) > 1 else None, saved_cursor))
    check("hot_grace_cursor", starts == [now - 32000, fill_ms - 2000]
          and saved_cursor == fill_ms and c.copy_cursor_ms() == fill_ms
          and all(s.get("status") == "COPY_ACCOUNT_POLLED" and s.get("deferred") == 1
                  and s.get("hot") is True and s.get("sweep") is False for s in (first, second)))
    check("deferred_raw_custody", first_state.get("pending_copy_fills") == [raw]
          and second_state.get("pending_copy_fills") == [raw]
          and fid not in core.dedupe.processed_copy and fid not in core.matcher.matched_copy_fill_ids
          and first.get("matched") == second.get("matched") == 0
          and not core.ledger.data["by_wallet"])
    core.reconciler.fetch_snapshot.assert_not_called()


if __name__ == "__main__":
    main()
