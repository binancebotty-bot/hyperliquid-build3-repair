#!/usr/bin/env python3
"""An abandoned send must have an explicit outcome.

A send_attempts row at pending_send is written before the physical order call (T1a): it is the crash record. Nothing
used to close those records, so 263 of them sat "pending" for up to 105 hours - invisible to every integrity bucket,
since such a row is neither terminal nor awaiting copy poll.

Two limits keep the bookkeeping honest, and both are pinned here: a row written AFTER this boot belongs to a process
that may still be alive (never called abandoned), and an attempt already booked in the shared ledger is never booked
twice (the in-process dedupe guard cannot see another engine).
"""
import csv
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
R = []


def check(n, ok, d=""):
    R.append(bool(ok))
    print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))


def main():
    TMP = Path(tempfile.mkdtemp(prefix="orphan_send_"))
    os.environ.update({"HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_WS_ENABLED": "0",
                       "HL_LIVE_LIQ_PARITY": "0", "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet"})
    import HL_Live_Copy_Service_Core as core
    NOW = core.utc_now_ms()

    def write_sends(rows):
        core.ensure_csv_header(core.SEND_ATTEMPTS_CSV, core.SEND_ATTEMPT_FIELDS)
        for r in rows:
            core.append_csv(core.SEND_ATTEMPTS_CSV, core.SEND_ATTEMPT_FIELDS, r)

    def abandoned_rows():
        if not core.RECONCILIATION_CSV.exists():
            return []
        return [r for r in csv.DictReader(open(core.RECONCILIATION_CSV, newline="", encoding="utf-8"))
                if r.get("terminal_state") == "SEND_ABANDONED_BY_RESTART"]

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

    led = core.ManualLedger(path=TMP / "led.json")
    g = core.SenderGateway(core.ConfigManager(), core.AuditLogWriter(), led)

    # 2. A row written after this boot belongs to a possibly-live process: not ours to judge.
    res_boot = g.terminalise_unresolved_sends_at_startup(boot_ms=NOW - 60_000)
    check("LIVE_ROW_NOT_CALLED_ABANDONED", res_boot.get("count") == 1 and res_boot.get("skipped_live") == 1, res_boot)
    check("ONLY_THE_PRE_BOOT_ROW_BOOKED", [r.get("intent_id") for r in abandoned_rows()] == ["int-old"],
          [r.get("intent_id") for r in abandoned_rows()])

    # 3. At a later boot that same row is now pre-boot, so it is booked then - not lost.
    res_later = g.terminalise_unresolved_sends_at_startup()
    check("LATER_BOOT_BOOKS_THE_REST", res_later.get("count") == 1, res_later)

    rows = abandoned_rows()
    check("SWEEP_WRITES_ONE_ROW_PER_PENDING_ATTEMPT", len(rows) == 2, len(rows))
    check("SWEEP_DOES_NOT_TOUCH_COMPLETED", all(r.get("intent_id") != "int-done" for r in rows),
          [r.get("intent_id") for r in rows])
    check("ABANDONED_ALLOWS_CLOSE", all(str(r.get("engine_can_close")).lower() == "true" for r in rows),
          [r.get("engine_can_close") for r in rows])
    check("ABANDONED_BLOCKS_SEND", all(str(r.get("engine_can_send")).lower() == "false" for r in rows),
          [r.get("engine_can_send") for r in rows])
    check("SWEEP_SENDS_NOTHING", all(not (r.get("exchange_order_id") or "") for r in rows),
          [r.get("exchange_order_id") for r in rows])
    check("NOTE_CARRIES_THE_ATTEMPT", all("attempt att-" in str(r.get("notes") or "") for r in rows),
          [r.get("notes") for r in rows])

    # 4. A second process (no in-memory knowledge of the first) must not book them again: the ledger is the authority.
    core._RECON_LAST_STATE["path"] = None
    core._RECON_LAST_STATE["last"] = {}
    res_again = g.terminalise_unresolved_sends_at_startup()
    check("SECOND_ENGINE_DOES_NOT_DOUBLE_BOOK",
          res_again.get("count") == 0 and res_again.get("skipped_booked") == 2, res_again)
    check("SWEEP_IDEMPOTENT", len(abandoned_rows()) == 2, len(abandoned_rows()))

    # 5. The default boundary is PROCESS START, not sweep time. A send started after this process booted belongs to a
    #    process that may still be alive, and must not be called abandoned however old it looks by the time we sweep.
    #    The sweep clock is faked forward by a minute so this is a real discriminator, not a race on test runtime.
    write_sends([dict(base, created_at_ms=core._PROCESS_START_MS + 3_000, attempt_id="att-after-boot",
                      intent_id="int-after-boot", leader_fill_id="lf-after-boot", leader_wallet="0x" + "1" * 40,
                      coin="DOGE", side="BUY", status="pending_send")])
    _real_now = core.utc_now_ms
    core.utc_now_ms = lambda: core._PROCESS_START_MS + 60_000
    try:
        res_after = g.terminalise_unresolved_sends_at_startup()  # no boot_ms: must fall back to process start
    finally:
        core.utc_now_ms = _real_now
    check("DEFAULT_BOUNDARY_IS_PROCESS_START", res_after.get("count") == 0 and res_after.get("skipped_live") == 1,
          res_after)
    check("AFTER_BOOT_SEND_NOT_BOOKED", all(r.get("intent_id") != "int-after-boot" for r in abandoned_rows()),
          [r.get("intent_id") for r in abandoned_rows()])

    print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
    return 1 if R.count(False) else 0


if __name__ == "__main__":
    sys.exit(main())
