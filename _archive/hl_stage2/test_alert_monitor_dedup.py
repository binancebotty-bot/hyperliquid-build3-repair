#!/usr/bin/env python3
"""ALERT rule, monitor-level proof: the Telegram sender and its per-fault dedup.

Vendor copy: _archive/hl_stage2/vendor_hl_monitor.py is a byte-identical copy of
trading_stack/_tools/hl_monitor.py (sha256 e6c01fcb20152ce01d0e2ad36a289585..., 43080 bytes),
which runs live as PID 33320. It is copied read-only so this suite never imports the live file
and never touches the live state file.

What is proven here, with a stub in place of the network:
  M0  push_settings() honours push_env renames and reports "not configured" when env is absent
      (the current live condition), without attempting a send.
  M1  a first evaluation with N red faults sends N alerts — this is the burst-on-first-send risk.
  M2  the same faults on later cycles send nothing (dedup).
  M3  a fault that clears is dropped from the sent set (re-arm).
  M4  that fault alerting again after the clear sends again.
  M5  a FAILED send is not recorded, so it is retried on the next cycle.
  M6  a successful send is persisted to the state file.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + str(detail)) if (detail and not cond) else ""))


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="alert_monitor_"))
    os.environ.pop("TELEGRAM_BOT_TOKEN", None)
    os.environ.pop("TELEGRAM_CHAT_ID", None)

    import vendor_hl_monitor as m

    m.STATE_PATH = tmp / "hl_monitor_state.json"
    CONFIG = {"push_env": {"bot_token": "TELEGRAM_BOT_TOKEN", "chat_id": "TELEGRAM_CHAT_ID"}}

    # M0. Config plumbing: absent env means "not configured" and no send is attempted at all.
    check("M0a_no_env_means_not_configured", m.push_settings(CONFIG) is None, repr(m.push_settings(CONFIG)))
    os.environ["TELEGRAM_BOT_TOKEN"] = "test-token-not-real"
    os.environ["TELEGRAM_CHAT_ID"] = "123456"
    check("M0b_env_present_is_configured", m.push_settings(CONFIG) == ("test-token-not-real", "123456"),
          repr(m.push_settings(CONFIG)))
    renamed = {"push_env": {"bot_token": "CUSTOM_TOKEN", "chat_id": "CUSTOM_CHAT"}}
    check("M0c_push_env_renames_are_honoured", m.push_settings(renamed) is None,
          "renamed env must be read, not the defaults")
    os.environ.pop("TELEGRAM_BOT_TOKEN", None)
    os.environ.pop("TELEGRAM_CHAT_ID", None)

    # Stub the two collaborators so no network call and no dependency on the live status file.
    pushes = []
    faults = {}

    m.collect_red_faults = lambda config, state=None: dict(faults)

    def fake_push(config, message):
        pushes.append(message)
        return True

    m.telegram_push_text = fake_push

    state = {}

    # M1. First evaluation with two red faults: two alerts (burst-on-first-send).
    faults.update({"fault:A": "HL RED: A", "fault:B": "HL RED: B"})
    m.process_red_faults(CONFIG, state)
    check("M1_first_send_bursts_per_fault", len(pushes) == 2 and sorted(state.get("red_sent", [])) == ["fault:A", "fault:B"],
          "pushes=%d red_sent=%s" % (len(pushes), state.get("red_sent")))

    # M2. Same faults again: nothing new.
    before = len(pushes)
    for _ in range(3):
        m.process_red_faults(CONFIG, state)
    check("M2_repeat_cycles_are_deduped", len(pushes) == before, "pushes went %d -> %d" % (before, len(pushes)))

    # M3. A clears: dropped from the sent set, B still red and still silent.
    del faults["fault:A"]
    m.process_red_faults(CONFIG, state)
    check("M3_cleared_fault_is_rearmed", sorted(state.get("red_sent", [])) == ["fault:B"], str(state.get("red_sent")))
    check("M3_cleared_fault_does_not_realert_itself", len(pushes) == before, "pushes=%d" % len(pushes))

    # M4. A comes back: exactly one new alert.
    faults["fault:A"] = "HL RED: A again"
    before = len(pushes)
    m.process_red_faults(CONFIG, state)
    check("M4_recurrence_after_clear_alerts_again", len(pushes) == before + 1, "pushes=%d" % len(pushes))

    # M5. A failed send is not recorded, so the next cycle retries it.
    attempts = []

    def failing_push(config, message):
        attempts.append(message)
        return False

    m.telegram_push_text = failing_push
    faults["fault:C"] = "HL RED: C"
    m.process_red_faults(CONFIG, state)
    first = len(attempts)
    m.process_red_faults(CONFIG, state)
    check("M5_failed_send_is_not_recorded_and_is_retried", first == 1 and len(attempts) == 2 and "fault:C" not in state.get("red_sent", []),
          "attempts=%d red_sent=%s" % (len(attempts), state.get("red_sent")))

    # M6. A successful send persists the key to the state file.
    m.telegram_push_text = fake_push
    m.process_red_faults(CONFIG, state)
    persisted = json.loads(Path(m.STATE_PATH).read_text()) if Path(m.STATE_PATH).exists() else {}
    check("M6_successful_send_is_persisted", "fault:C" in persisted.get("red_sent", []), str(persisted.get("red_sent")))

    failed = [n for n, okv in RESULTS if not okv]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
    if failed:
        print("GAP::" + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
