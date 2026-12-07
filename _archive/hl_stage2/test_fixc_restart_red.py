#!/usr/bin/env python3
"""A terminal audit row written before restart suppresses stale replay duplication."""
from __future__ import annotations

import csv
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILL_ID = "STALE-RESTART-DURABLE-001"
LEADER = "0x" + "a" * 40


def main() -> None:
    audit_dir = Path(tempfile.mkdtemp(prefix="fixc_restart_"))
    env = os.environ.copy()
    env.update({
        "HL_LIVE_AUDIT_DIR": str(audit_dir),
        "HL_LIVE_ENV_FILE": "/nonexistent",
        "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
        "HL_LIVE_WS_ENABLED": "0",
        "HL_LIVE_HOT_SEND_WORKERS": "1",
        "HL_LIVE_PREWARM_SYMBOL_META": "0",
        "HL_LIVE_PREWARM_SDK_CLIENT": "0",
    })
    seed_code = f'''\
import sys
from pathlib import Path
sys.path.insert(0, {str(HERE)!r})
import HL_Live_Copy_Service_Core as c
c.ensure_dirs()
c.AuditLogWriter().append_reconciliation(
    "STALE_SNAPSHOT_REPLAY_SKIPPED", "STALE_WS_SNAPSHOT_IGNORED",
    leader_wallet={LEADER!r}, leader_fill_id={FILL_ID!r}, coin="BTC",
    terminal_state="STALE_WS_SNAPSHOT_IGNORED")
'''
    subprocess.run([sys.executable, "-c", seed_code], env=env, check=True)

    replay_code = f'''\
import sys
from pathlib import Path
sys.path.insert(0, {str(HERE)!r})
import HL_Live_Copy_Service_Core as c
c.USER_WALLET = "0x" + "c" * 40
fill = c.LeaderFill({FILL_ID!r}, {LEADER!r}, "BTC", "BUY", 100.0, 0.1, 1,
                    "WS_SNAPSHOT", 0, {{"oid": "91001", "dir": "Open Long", "created_at_ms": 1}})
core = c.LiveCopyCore(source_csv=Path({str(audit_dir / 'none.csv')!r}))
core._process_leader_fill_inner(fill)
core.stop()
'''
    subprocess.run([sys.executable, "-c", replay_code], env=env, check=True)

    terminal_file = audit_dir / "append_only" / "reconciliation.csv"
    with terminal_file.open(newline="", encoding="utf-8") as f:
        rows = [row for row in csv.DictReader(f)
                if row.get("leader_fill_id") == FILL_ID and row.get("terminal_state")]
    assert len(rows) == 1, f"expected one terminal row, found {len(rows)}: {rows!r}"
    print(f"PASS: {len(rows)} terminal row for {FILL_ID} after restart")


if __name__ == "__main__":
    main()
