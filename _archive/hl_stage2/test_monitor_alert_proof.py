#!/usr/bin/env python3
"""Monitor / alert path proof (fault -> alert visible -> alert clears on recovery).

Each block drives one fault class through the real function that decides what the operator sees.
RESULT:: lines: PASS = behaviour as required; FAIL = a gap (red test) with the observed value.
Run: python test_monitor_alert_proof.py     # no network, no orders, writes only to a temp audit dir.
"""
from __future__ import annotations

import json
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
    def rejects(n, cat="SIZE_OR_NOTIONAL_REJECTED"):
        return [{"status": "ORDER_REJECTED", "reject_category": cat, "created_at_ms": now - 1000} for _ in range(n)]

    rej = m._build_health_summary(st, integ({}), now_ms=now, send_attempts=rejects(25))
    check("F3_reject_burst_raises_banner_alert", rej["level"] == "amber" and "rejected" in rej["text"], rej["text"])
    ioc = m._build_health_summary(st, integ({}), now_ms=now, send_attempts=rejects(25, "IOC_NO_IMMEDIATE_MATCH"))
    check("F3_ioc_no_match_rejects_stay_green", ioc["level"] == "green", ioc["text"])
    old = [dict(r, created_at_ms=now - 900_000) for r in rejects(25)]
    check("F3_reject_burst_clears_outside_window", m._build_health_summary(st, integ({}), now_ms=now, send_attempts=old)["level"] == "green", "")

    # F4. Dead / unhealthy websocket feed reaches the banner?
    ws_deg = m._build_health_summary(st, integ({}), now_ms=now,
                                     ws={"ws_status": "WS_DEGRADED", "socket_open": True, "last_pong_ms": now - 1000})
    check("F4_ws_degraded_reaches_banner", ws_deg["level"] == "amber" and "websocket" in ws_deg["text"], ws_deg["text"])
    ws_dead = m._build_health_summary(st, integ({}), now_ms=now,
                                      ws={"ws_status": "WS_DEGRADED", "socket_open": False, "last_pong_ms": now - 600_000})
    check("F4_ws_dead_past_window_is_red", ws_dead["level"] == "red", ws_dead["text"])
    stall_amber = m._build_health_summary(st, integ({}), now_ms=now,
                                          ws={"ws_status": "WS_DEGRADED", "socket_open": True, "last_pong_ms": now - 60_000})
    check("F4_stalled_pong_60s_is_amber", stall_amber["level"] == "amber", stall_amber["text"])
    stall_red = m._build_health_summary(st, integ({}), now_ms=now,
                                        ws={"ws_status": "WS_DEGRADED", "socket_open": True, "last_pong_ms": now - 150_000})
    check("F4_stalled_pong_150s_is_red", stall_red["level"] == "red", stall_red["text"])
    # a reconnect: the old socket's pong is 10 min old, the new socket opened 30 s ago - must not be red
    reconn = m._build_health_summary(st, integ({}), now_ms=now, ws={"ws_status": "WS_DEGRADED", "socket_open": True,
                                     "last_pong_ms": now - 600_000, "socket_opened_at_ms": now - 30_000})
    check("F4_reconnect_is_not_a_false_red", reconn["level"] == "amber", reconn["text"])
    # an open socket whose last pong is 3 min old (opened long ago) stays red
    stuck = m._build_health_summary(st, integ({}), now_ms=now, ws={"ws_status": "WS_DEGRADED", "socket_open": True,
                                    "last_pong_ms": now - 180_000, "socket_opened_at_ms": now - 3_600_000})
    check("F4_open_socket_pong_3min_old_stays_red", stuck["level"] == "red", stuck["text"])
    ws_start = m._build_health_summary(st, integ({}), now_ms=now, ws={"ws_status": "WS_STARTING", "socket_open": False})
    check("F4_ws_startup_grace_stays_green", ws_start["level"] == "green", ws_start["text"])
    ws_ok = m._build_health_summary(st, integ({}), now_ms=now, ws={"ws_status": "WS_OK", "socket_open": True, "last_pong_ms": now})
    check("F4_ws_ok_is_green", ws_ok["level"] == "green", ws_ok["text"])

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

    # F7. Cycle stats: empty gives zeros; nearest-rank p95; a failing service-state writer never fails a cycle
    check("F7_empty_cycle_stats_are_zero", c._cycle_ms_stats([]) == {"cycle_ms_max": 0, "cycle_ms_p95": 0, "cycle_ms_samples": 0},
          c._cycle_ms_stats([]))
    s4 = c._cycle_ms_stats([10, 20, 30, 1000])
    check("F7_cycle_stats_max_and_p95", s4["cycle_ms_max"] == 1000 and s4["cycle_ms_p95"] == 1000 and s4["cycle_ms_samples"] == 4, s4)
    s20 = c._cycle_ms_stats(list(range(1, 21)))
    check("F7_cycle_p95_nearest_rank_of_20", s20["cycle_ms_p95"] == 19, s20)
    worker = c._LatestStatusWriteWorker("proof-writer")
    seen = []
    worker.report_failure = lambda exc: seen.append(type(exc).__name__)

    def failing_writer():
        raise OSError("disk full")

    worker.submit(failing_writer)  # would raise here if the worker let the error out
    worker.join_until(time.monotonic() + 5)
    check("F7_failing_writer_reported_as_failure", seen == ["OSError"], seen)

    # G. A red banner item reaches the alert sender, once, deduped, and again only after it clears.
    # The engine banner writer (same function that renders the banner) writes banner_red_state.json; the watchdog
    # alert route (watchdog/run_watchdog.py write_once) reads that file. Fake sender only: nothing reaches Telegram.
    import csv
    import datetime as dt
    watchdog_dir = HERE.parents[1] / "watchdog"
    sys.path.insert(0, str(watchdog_dir))
    import run_watchdog as wd

    audit = m.LIVE_COPY_AUDIT_DIR  # the banner writer and the watchdog share this dir
    (audit / "append_only").mkdir(parents=True, exist_ok=True)
    env_file = tmp / "alert_engine.env"
    env_file.write_text("HL_TESTNET_AGENT_PRIVATE_KEY=fake-test-value\nHL_TESTNET_ACCOUNT_ADDRESS=0x" + "1" * 40 + "\n", encoding="utf-8")
    rec_fields = ["created_at_ms", "ts", "intent_id", "coin", "terminal_state", "action", "status"]

    def iso_ms(ms):
        return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).isoformat()

    def write_rows(rows):
        with m.LIVE_COPY_RECONCILIATION_CSV.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=rec_fields)
            w.writeheader()
            w.writerows(rows)

    # the engine files the banner reads: fresh service state, green integrity, a fresh exchange snapshot
    m.atomic_write_json(m.LIVE_COPY_SERVICE_STATE_FILE, st)
    m.atomic_write_json(m.LIVE_COPY_INTEGRITY_STATUS_FILE, integ({}))
    m.atomic_write_json(audit / "exchange_account_snapshot.json",
                        {"created_at": dt.datetime.now(dt.timezone.utc).isoformat(), "spot_usdc_read_ok": True})

    # a fresh close-failure row: the watchdog's own close-retry check stays silent on it, so only the banner can alert
    fault_row = {"created_at_ms": str(now - 1000), "ts": iso_ms(now - 1000), "intent_id": "close-alert-1", "coin": "BTC",
                 "terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED", "action": "CLOSE", "status": "CLOSE_FAILED"}
    write_rows([fault_row])
    payload = m.write_banner_red_state()
    check("G1_banner_red_for_close_failure_row", payload.get("level") == "red" and payload.get("red"), str(payload))

    sent = []

    def fake_sender(message):
        sent.append(message)
        return True

    def banner_alerts():
        return [x for x in sent if "banner red" in x]

    wd_now = dt.datetime.now(dt.timezone.utc)
    wd.write_once(audit, wd_now, env_file, alert_sender=fake_sender)
    check("G2_red_banner_item_reaches_alert_sender_once", len(banner_alerts()) == 1 and "close" in banner_alerts()[0].lower(),
          f"banner alerts={banner_alerts()[:1]}")
    m.write_banner_red_state()
    wd.write_once(audit, wd_now + dt.timedelta(seconds=30), env_file, alert_sender=fake_sender)
    check("G3_same_fault_not_resent", len(banner_alerts()) == 1, f"banner alerts={len(banner_alerts())}")

    write_rows([])
    cleared = m.write_banner_red_state()
    check("G4_banner_clears_when_fault_clears", cleared.get("level") != "red" and cleared.get("red") == [], str(cleared))
    wd.write_once(audit, wd_now + dt.timedelta(seconds=60), env_file, alert_sender=fake_sender)
    write_rows([dict(fault_row, created_at_ms=str(now - 500), ts=iso_ms(now - 500), intent_id="close-alert-2")])
    m.write_banner_red_state()
    wd.write_once(audit, wd_now + dt.timedelta(seconds=90), env_file, alert_sender=fake_sender)
    check("G5_new_fault_after_clear_alerts_again", len(banner_alerts()) == 2, f"banner alerts={len(banner_alerts())}")

    # H. The writer file: atomic (no temp file left behind), stamped, green when nothing is red.
    write_rows([])  # clear the last fault first; G5 left one in place
    m.write_banner_red_state()
    cleared_file = json.loads(m.BANNER_RED_STATE_FILE.read_text(encoding="utf-8"))
    check("H1_writer_file_is_stamped", isinstance(cleared_file.get("written_at_ms"), int) and cleared_file["written_at_ms"] > 0,
          str(cleared_file)[:200])
    check("H2_no_temp_file_left_behind", not any(p.name.endswith(".tmp") for p in m.LIVE_COPY_AUDIT_DIR.glob("banner_red_state*")))
    check("H3_green_writes_empty_red_list", cleared_file.get("red") == [], str(cleared_file)[:200])

    failures = [r for r in RESULTS if not r[1]]
    print("TOTAL=%d FAILED=%d" % (len(RESULTS), len(failures)))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
