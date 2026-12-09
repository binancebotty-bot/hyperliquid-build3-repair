#!/usr/bin/env python3
"""An abandoned send must have an explicit outcome.

A send_attempts row at pending_send is written before the physical order call (T1a): it is the crash record. Nothing
used to close those records, so 263 of them sat "pending" for up to 105 hours - invisible to every integrity bucket,
since such a row is neither terminal nor awaiting copy poll. This pins both halves of the repair: the status reports
them, and startup books them as an explicit UNKNOWN outcome without sending anything.
"""
import csv
import os
import sys
import tempfile
import time
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="orphan_send_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_WS_ENABLED": "0",
                   "HL_LIVE_LIQ_PARITY": "0", "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet"})
sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as core

R = []
NOW = core.utc_now_ms()


def check(n, ok, d=""):
    R.append(bool(ok))
    print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))


def write_sends(rows):
    core.ensure_csv_header(core.SEND_ATTEMPTS_CSV, core.SEND_ATTEMPT_FIELDS)
    for r in rows:
        core.append_csv(core.SEND_ATTEMPTS_CSV, core.SEND_ATTEMPT_FIELDS, r)


base = {"exchange_order_id": "", "error": "", "terminal_state": "", "reject_category": ""}
write_sends([
    dict(base, created_at_ms=NOW - 3600_000, attempt_id="att-old", intent_id="int-old", leader_fill_id="lf-old",
         leader_wallet="0x" + "1" * 40, coin="BTC", side="SELL", status="pending_send"),
    dict(base, created_at_ms=NOW - 5_000, attempt_id="att-fresh", intent_id="int-fresh", leader_fill_id="lf-fresh",
         leader_wallet="0x" + "1" * 40, coin="LIT", side="SELL", status="pending_send"),
    dict(base, created_at_ms=NOW - 7200_000, attempt_id="att-done", intent_id="int-done", leader_fill_id="lf-done",
         leader_wallet="0x" + "1" * 40, coin="SOL", side="SELL", status="ORDER_FILLED"),
])

# 1. The integrity status can SEE an abandoned send (it could not before: such a row fell in no bucket).
status = core.build_live_integrity_status()
issues = status.get("counts") or {}
check("STATUS_SEES_UNRESOLVED_SENDS", issues.get("sends_without_outcome") == 1, issues.get("sends_without_outcome"))
check("STATUS_IS_RED", str(status.get("status")) == "RED", status.get("status"))
check("REASON_NAMES_THE_SEND",
      any(str(x).startswith("SEND_OUTCOME_UNKNOWN") for x in (status.get("reasons") or [])), status.get("reasons"))

# 2. Startup books them as an explicit UNKNOWN outcome, one row each, and sends nothing.
led = core.ManualLedger(path=TMP / "led.json")
g = core.SenderGateway(core.ConfigManager(), core.AuditLogWriter(), led)
res = g.terminalise_unresolved_sends_at_startup()
check("SWEEP_REPORTS_COUNT", res.get("count") == 2, res)
rows = [r for r in csv.DictReader(open(core.RECONCILIATION_CSV, newline="", encoding="utf-8"))]
abandoned = [r for r in rows if r.get("terminal_state") == "SEND_ABANDONED_BY_RESTART"]
check("SWEEP_WRITES_ONE_ROW_PER_PENDING_ATTEMPT", len(abandoned) == 2, len(abandoned))
check("SWEEP_DOES_NOT_TOUCH_COMPLETED", all(r.get("intent_id") != "int-done" for r in abandoned),
      [r.get("intent_id") for r in abandoned])
check("ABANDONED_ALLOWS_CLOSE", all(str(r.get("engine_can_close")).lower() == "true" for r in abandoned),
      [r.get("engine_can_close") for r in abandoned])
check("ABANDONED_BLOCKS_SEND", all(str(r.get("engine_can_send")).lower() == "false" for r in abandoned),
      [r.get("engine_can_send") for r in abandoned])

# 3. Nothing was sent: no order ids were written by the sweep.
check("SWEEP_SENDS_NOTHING", all(not (r.get("exchange_order_id") or "") for r in abandoned),
      [r.get("exchange_order_id") for r in abandoned])

# 4. Running it twice must not duplicate the bookkeeping row.
before = len(abandoned)
g.terminalise_unresolved_sends_at_startup()
after = len([r for r in csv.DictReader(open(core.RECONCILIATION_CSV, newline="", encoding="utf-8"))
             if r.get("terminal_state") == "SEND_ABANDONED_BY_RESTART"])
check("SWEEP_IDEMPOTENT", after == before, (before, after))

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
sys.exit(1 if R.count(False) else 0)
