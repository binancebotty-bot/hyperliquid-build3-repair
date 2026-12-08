#!/usr/bin/env python3
"""ALERT rule, red test: anything red in the banner must also reach Telegram, once per fault,
re-alerting only after the fault clears.

Contract under test (a stub sink, no network, no credentials):
    the health/banner module exposes an injectable alert sink, and when a banner goes red it
    emits ONE alert per distinct fault key; repeating the same red emits nothing further;
    a cleared fault that recurs emits again; two distinct simultaneous faults emit two alerts.

Each check prints RESULT:: and the file exits non-zero when any check fails, so a missing
implementation reads as a RED test naming a gap rather than as a silent skip.

Run: python test_alert_telegram_dedup_red.py
"""

from __future__ import annotations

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
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + str(detail)) if (detail and not cond) else ""))


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="alert_dedup_"))
    os.environ.update({
        "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
        "HL_LIVE_ENV_FILE": str(tmp / "none.env"), "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
        "HL_LIVE_HOT_SEND_WORKERS": "2",
    })
    import HL_Copy_App_SSOT as m

    # A0. The seam must exist before anything else can be asserted. Without it there is no
    # Telegram dispatch path at all, and the rule cannot be satisfied by the engine.
    seam = getattr(m, "ALERT_SINK", None)
    has_setter = hasattr(m, "set_alert_sink")
    check("A0_alert_sink_seam_exists", seam is not None or has_setter,
          "no ALERT_SINK attribute and no set_alert_sink() on the banner module")

    sent = []

    def sink(text, key=None):
        sent.append((str(key), str(text)))

    if has_setter:
        m.set_alert_sink(sink)
    else:
        m.ALERT_SINK = sink

    now = int(time.time() * 1000)
    st = {"last_state_write_ms": now, "created_at_ms": now, "started_at_ms": now - 60_000, "networks": {}}

    def integ(counts):
        return {"status": "GREEN", "available": True, "reasons": [], "counts": {},
                "hard_copy_invariant": {"counts": counts}}

    def health(service, counts=None):
        return m._build_health_summary(service, integ(counts or {}), now_ms=now)

    # A1. A red banner emits exactly one alert.
    red = health(st, {"ACTIVE_RED": 1})
    check("A1_red_banner_emits_alert", red["level"] == "red" and len(sent) == 1,
          "level=%s alerts=%d" % (red["level"], len(sent)))

    # A2. The same fault still red on the next evaluation emits nothing further (dedup).
    for _ in range(3):
        health(st, {"ACTIVE_RED": 1})
    check("A2_repeat_red_is_deduped", len(sent) == 1, "alerts=%d after 4 evaluations of the same fault" % len(sent))

    # A3. Recovering to green emits nothing, and re-arms the fault.
    green = health(st, {"ACTIVE_RED": 0})
    check("A3_green_emits_nothing", green["level"] != "red" and len(sent) == 1,
          "level=%s alerts=%d" % (green["level"], len(sent)))

    # A4. The same fault recurring AFTER a clear alerts again.
    health(st, {"ACTIVE_RED": 1})
    check("A4_recurrence_after_clear_alerts_again", len(sent) == 2, "alerts=%d" % len(sent))

    # A5. Two distinct simultaneous faults produce one alert each, not one merged alert.
    sent.clear()
    health(dict(st, last_state_write_ms=now - 200_000, created_at_ms=now - 200_000), {"ACTIVE_RED": 0})
    hung_alerts = len(sent)
    health(dict(st, last_state_write_ms=now - 200_000, created_at_ms=now - 200_000), {"ACTIVE_RED": 1})
    distinct = len(sent)
    check("A5_two_distinct_faults_two_alerts", hung_alerts == 1 and distinct >= 2,
          "hung=%d hung+active_red=%d" % (hung_alerts, distinct))

    failed = [n for n, okv in RESULTS if not okv]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failed)))
    if failed:
        print("GAP::ALERT_NO_TELEGRAM_DISPATCH | missing checks: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
