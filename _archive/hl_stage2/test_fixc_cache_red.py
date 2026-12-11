#!/usr/bin/env python3
"""Durable fill lookup stays cheap and notices local and external appends."""
from __future__ import annotations

import csv
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(tempfile.mkdtemp(prefix="fixc_cache_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(ROOT),
    "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
    "HL_LIVE_WS_ENABLED": "0",
    "HL_LIVE_HOT_SEND_WORKERS": "1",
    "HL_LIVE_PREWARM_SYMBOL_META": "0",
    "HL_LIVE_PREWARM_SDK_CLIENT": "0",
})
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as core  # noqa: E402


def main() -> None:
    send_csv = ROOT / "send_attempts.csv"
    recon_csv = ROOT / "reconciliation.csv"
    core.SEND_ATTEMPTS_CSV = send_csv
    core.RECONCILIATION_CSV = recon_csv
    with send_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=core.SEND_ATTEMPT_FIELDS)
        writer.writeheader()
        for i in range(100_000):
            writer.writerow({"attempt_id": f"seed-{i}", "leader_fill_id": f"seed-fill-{i}",
                             "terminal_state": "SENT"})

    audit = core.AuditLogWriter()
    target = "CACHE-TARGET-001"
    first_started = time.perf_counter()
    assert not audit.has_durable_fill_row(target)
    first_seconds = time.perf_counter() - first_started
    steady_started = time.perf_counter()
    assert not audit.has_durable_fill_row(target)
    steady_seconds = time.perf_counter() - steady_started
    assert steady_seconds < 0.05, f"steady lookup took {steady_seconds * 1000:.1f} ms"

    local_fill = "CACHE-LOCAL-002"
    audit.append_send_attempt({"attempt_id": "local", "leader_fill_id": local_fill,
                               "terminal_state": "SENT"})
    assert local_fill in core._DURABLE_FILL_CACHE[str(send_csv)]["ids"], "local append did not update cache"
    assert audit.has_durable_fill_row(local_fill), "local append was not cached"

    external_fill = "CACHE-EXTERNAL-003"
    with send_csv.open("a", newline="", encoding="utf-8") as f:
        csv.DictWriter(f, fieldnames=core.SEND_ATTEMPT_FIELDS).writerow(
            {"attempt_id": "external", "leader_fill_id": external_fill, "terminal_state": "SENT"})
    assert audit.has_durable_fill_row(external_fill), "external append was not detected"
    print(f"PASS: first={first_seconds * 1000:.1f} ms steady={steady_seconds * 1000:.3f} ms")


if __name__ == "__main__":
    main()
