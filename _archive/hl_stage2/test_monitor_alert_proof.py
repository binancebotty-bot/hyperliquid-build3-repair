#!/usr/bin/env python3
"""Monitor / alert path proof (fault -> alert visible -> alert clears on recovery).

Each block drives one fault class through the real function that decides what the operator sees.
RESULT:: lines: PASS = behaviour as required; FAIL = a gap (red test) with the observed value.
Run: python test_monitor_alert_proof.py     # no network, no orders, writes only to a temp audit dir.
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []
W = ["0x%040x" % i for i in range(1, 4)]


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + str(detail)) if (detail and not cond) else ""))


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="monitor_alert_"))
    os.environ.update({
        "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet",
        "HL_LIVE_ENV_FILE": str(tmp / "none.env"), "HL_LIVE_SCOPE_SWEEP_THREAD": "0", "HL_LIVE_HOT_SEND_WORKERS": "2",
    })
    import HL_Copy_App_SSOT as m

    now = int(time.time() * 1000)
    st = {"last_state_write_ms": now, "created_at_ms": now, "started_at_ms": now - 60_000, "networks": {}}

    def integ(counts, pa=None):
        d = {"status": "GREEN", "available": True, "reasons": [], "counts": {}, "hard_copy_invariant": {"counts": counts}}
        if pa is not None:
            d["position_assignment"] = pa
        return d

    def health(service, counts=None, pa=None):
        return m._build_health_summary(service, integ(counts or {}, pa=pa), now_ms=now)

    # F1. Engine process hung: the engine stops writing its state file
    hung = health(dict(st, last_state_write_ms=now - 200_000, created_at_ms=now - 200_000))
    check("F1_hung_engine_raises_red", hung["level"] == "red" and "has not reported" in hung["text"], hung["text"])
    fresh = health(st)
    check("F1_hung_engine_clears_on_recovery", "has not reported" not in fresh["text"], fresh["text"])
    missing = m._build_health_summary({}, integ({}), now_ms=now)
    check("F1_missing_engine_status_raises_red", missing["level"] == "red" and "not running" in missing["text"], missing["text"])

    # F2. New ACTIVE_RED integrity row
    ar = health(st, {"ACTIVE_RED": 1})
    check("F2_active_red_row_raises_red", ar["level"] == "red" and "active red" in ar["text"], ar["text"])
    ok = health(st, {"ACTIVE_RED": 0})
    check("F2_active_red_clears_on_recovery", ok["level"] == "green", ok["text"])

    # F3. Send failure / reject burst
    burst = health(dict(st, entry_sends_blocked_reason="SENDER_KEY_NOT_VALID"))
    check("F3_sender_key_block_visible_on_banner", burst["level"] == "red", burst["text"])
    cleared = health(st)
    check("F3_send_block_clears_on_recovery", cleared["level"] == "green", cleared["text"])
    rej = health(dict(st, send_rejects_last_5min=25, send_block_reason="SYMBOL_REJECT_CIRCUIT"))
    check("F3_reject_burst_raises_banner_alert", rej["level"] in {"red", "amber"}, rej["text"])

    # F4. Dead / unhealthy websocket feed reaches the banner?
    ws_deg = health(dict(st, ws_status="WS_DEGRADED", ws_enabled=True))
    check("F4_ws_degraded_reaches_banner", ws_deg["level"] in {"red", "amber"}, ws_deg["text"])

    # F5. Account / position mismatch
    pa_bad = {"exchange_manual_mismatches": [{"coin": "XYZ", "manual": 0.3}]}
    mm = health(st, pa=pa_bad)
    check("F5_engine_lost_ledger_position_raises_red", mm["level"] == "red" and "disagree" in mm["text"], mm["text"])
    pa_ok = {"exchange_manual_mismatches": [{"coin": "PLTR", "manual": 0}]}
    stranded = health(st, pa=pa_ok)
    check("F5_stranded_position_does_not_raise_mismatch", "disagree" not in stranded["text"], stranded["text"])
    cleared_mm = health(st, pa={"exchange_manual_mismatches": []})
    check("F5_mismatch_clears_on_recovery", "disagree" not in cleared_mm["text"], cleared_mm["text"])

    # F6. WebSocket socket open but pong stalled (silent dead socket)
    import HL_Live_Copy_Service_Core as c
    ws = c.WSManager(W, c.LeaderFillIngestor())
    ws.enabled = True
    ws._started_ms = now - 600_000
    ws._thread = threading.current_thread()
    ws._socket_open = True
    ws._socket_opened_at_ms = now - 600_000
    ws._subscribed = set(c.normalise_wallet(w) for w in W)
    for w in W:
        ws.last_msg_ms[w] = now - 1000
    ws._last_ping_ms = now - 5_000
    ws._last_pong_ms = now - 5_000

    def grade():
        return ws.write_health()["ws_summary"]["ws_status"]

    check("F6_healthy_socket_is_ws_ok", grade() == "WS_OK", grade())
    ws._last_pong_ms = now - 120_000  # pings go out every 25 s, no pong for 2 minutes
    check("F6_pong_stalled_socket_is_not_ok", grade() != "WS_OK", grade())
    ws._last_pong_ms = now - 5_000
    check("F6_pong_recovered_clears", grade() == "WS_OK", grade())

    failures = [r for r in RESULTS if not r[1]]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failures)))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
