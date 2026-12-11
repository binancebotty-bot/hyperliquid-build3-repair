#!/usr/bin/env python3
"""Snapshot-ID banner race (12-11). The entry gate compared the copy-poll stamp's snapshot id with the id in
exchange_account_snapshot.json. The engine writes the snapshot file and the stamp separately, so a poll cycle
that has just replaced the snapshot but not yet re-stamped the poll state reads as COPY_POLL_STALE.
Fix under test: a complete replacement may use the grace window (HL_LIVE_SNAPSHOT_ID_GRACE_MS, default 20000);
partial replacements fail closed. The freshness limit (HL_LIVE_COPY_POLL_ENTRY_BLOCK_MS) still applies.

Run: python test_snapshot_id_race_20261211.py   # RESULT:: markers, exit 0/1. No network, no orders.
"""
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


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if (detail and not cond) else ""))


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="snapid_race_"))
    os.environ["HL_LIVE_AUDIT_DIR"] = str(tmp)
    os.environ["HL_LIVE_GATES_ALERT_ONLY"] = "0"
    os.environ["HL_LIVE_COPY_POLL_ENTRY_BLOCK_MS"] = "300000"
    os.environ["HL_LIVE_SNAPSHOT_ID_GRACE_MS"] = "20000"
    import HL_Live_Copy_Service_Core as c

    now = int(time.time() * 1000)

    def seed(stamp_ms: int, stamp_id: str, snap_ms: int, snap_id: str, *, complete: bool = True,
             primary_valid: bool = True) -> None:
        c.COPY_POLL_STATE_FILE.write_text(json.dumps({"last_exchange_snapshot_refresh_ms": stamp_ms,
                                                      "last_exchange_snapshot_id": stamp_id}))
        snapshot = {"snapshot_id": snap_id, "created_at_ms": snap_ms}
        if complete:
            snapshot.update({"positions_by_coin": {}, "xyz_read_ok": True, "spot_usdc_read_ok": True,
                             "account_mode": "standard"})
            if primary_valid:
                snapshot["raw"] = {"assetPositions": []}
        c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE.write_text(json.dumps(snapshot))

    # 1. Stamp and snapshot agree: fresh.
    seed(now - 5_000, "aaa", now - 5_000, "aaa")
    check("ids_match_fresh_passes", c._validated_truth_stale_reason() == "", c._validated_truth_stale_reason())

    # 2. Race: complete snapshot replaced 3 s ago, stamp still carries the previous id 9 s old. Must NOT block.
    seed(now - 9_000, "old", now - 3_000, "new")
    r = c._validated_truth_stale_reason()
    check("in_flight_replacement_passes", r == "", f"got {r!r}")

    # 2b. A recent partial replacement is not proof of fresh ownership truth.
    seed(now - 9_000, "old", now - 3_000, "partial", complete=False)
    r = c._validated_truth_stale_reason()
    check("fresh_partial_replacement_blocks", r == "COPY_POLL_STALE", f"got {r!r}")

    # 2c. Successful supplemental reads cannot make a malformed primary clearinghouse response complete.
    seed(now - 9_000, "old", now - 3_000, "missing-primary", primary_valid=False)
    r = c._validated_truth_stale_reason()
    check("fresh_missing_primary_positions_blocks", r == "COPY_POLL_STALE", f"got {r!r}")

    # 3. Stamp never caught up with a snapshot replaced 60 s ago. Must block.
    seed(now - 61_000, "old", now - 60_000, "new")
    r = c._validated_truth_stale_reason()
    check("unreconciled_replacement_blocks", r == "COPY_POLL_STALE", f"got {r!r}")

    # 4. Stamp older than the freshness limit. Must block, regardless of ids.
    seed(now - 400_000, "x", now - 400_000, "x")
    r = c._validated_truth_stale_reason()
    check("old_stamp_blocks", r == "COPY_POLL_STALE", f"got {r!r}")

    # 5. Missing stamp id fails closed.
    seed(now - 5_000, "", now - 5_000, "aaa")
    r = c._validated_truth_stale_reason()
    check("missing_stamp_id_blocks", r == "COPY_POLL_STALE", f"got {r!r}")

    failed = [n for n, ok in RESULTS if not ok]
    print("RESULT::SUMMARY_%d_of_%d" % (len(RESULTS) - len(failed), len(RESULTS)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
