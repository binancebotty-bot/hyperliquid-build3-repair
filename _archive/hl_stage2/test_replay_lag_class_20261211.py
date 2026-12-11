#!/usr/bin/env python3
"""Replay lag is REPLAY, not a latency CRITICAL (12-11). A leader fill replayed after a restart is 2.5 h old at intent time,
so leader_to_intent_ms is huge while every send-path component is fast. It was labelled CRITICAL SLOW_UNKNOWN, which reads
as a send-path fault. Fix under test: a leader_to_intent delay over 10 minutes is WARN REPLAY_LAG. Send-path slowness
(queue, exchange call, symbol, sdk) and ordinary slow intents keep their existing classes.

Run: python test_replay_lag_class_20261211.py   # RESULT:: markers, exit 0/1. No network, no orders.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(cond)))
    print("RESULT::%s_%s%s" % (name, "PASS" if cond else "FAIL", (" | " + detail) if (detail and not cond) else ""))


def timing(**kw) -> dict:
    base = {"leader_to_send_attempt_ms": 0, "leader_to_intent_ms": 0, "queue_wait_ms": 0,
            "intent_to_send_start_ms": 0, "symbol_resolve_ms": 0, "sdk_client_ms": 0, "exchange_call_ms": 0}
    base.update(kw)
    base["leader_to_send_attempt_ms"] = base["leader_to_intent_ms"] + base["intent_to_send_start_ms"] + base["exchange_call_ms"]
    return base


def main() -> None:
    tmp = tempfile.mkdtemp(prefix="replay_lag_")
    os.environ["HL_LIVE_AUDIT_DIR"] = tmp
    os.environ["HL_LIVE_HL_PRIVATE_KEY"] = ""  # no real sender: the test never reaches the exchange
    import HL_Live_Copy_Service_Core as core  # noqa: E402

    gw = core.SenderGateway

    # The 10:07:25 BTC intent a022bc50: 8,955,008 ms leader-to-intent, every send-path component fast.
    replay = gw.classify_latency(timing(leader_to_intent_ms=8955008, intent_to_send_start_ms=1354, exchange_call_ms=0))
    check("replay_lag_is_warn_not_critical", replay == ("WARN", "REPLAY_LAG"), f"got {replay}")

    # Ordinary intent delay (no replay) stays CRITICAL SLOW_UNKNOWN.
    ordinary = gw.classify_latency(timing(leader_to_intent_ms=5000))
    check("ordinary_unknown_delay_stays_critical", ordinary == ("CRITICAL", "SLOW_UNKNOWN"), f"got {ordinary}")

    # A slow queue is a real send-path fault and stays CRITICAL even when the leader-to-intent delay is large.
    queue = gw.classify_latency(timing(leader_to_intent_ms=4000, queue_wait_ms=2000))
    check("slow_queue_stays_critical", queue == ("CRITICAL", "SLOW_QUEUE_WAIT"), f"got {queue}")

    failed = [n for n, ok in RESULTS if not ok]
    print("RESULT::SUMMARY_%d_of_%d" % (len(RESULTS) - len(failed), len(RESULTS)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
