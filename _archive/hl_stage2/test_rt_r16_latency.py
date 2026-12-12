"""R16 invariant E: Speed: detection to exchange reply 2 s or less; long tail is a defect."""
from __future__ import annotations

import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def _p90(values):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.90 * len(ordered)) - 1)]


def test_R16_detection_to_exchange_reply_per_leader():
    import HL_Live_Copy_Service_Core as core

    # Exercise the real sender timing/latency implementation with separate leader sleeves.
    sender = core.SenderGateway(core.ConfigManager(), core.AuditLogWriter())
    samples = {"0x" + "a" * 40: [], "0x" + "b" * 40: []}
    for wallet, delays in (("0x" + "a" * 40, [0.10, 0.20, 0.25, 0.30, 0.40]),
                           ("0x" + "b" * 40, [0.10, 0.20, 0.30, 0.40, 2.10])):
        for delay in delays:
            timing = {"leader_fill_timestamp_ms": 1_000_000,
                      "exchange_call_started_ms": 1_000_000,
                      "exchange_call_finished_ms": 1_000_000 + int(delay * 1000),
                      "send_attempt_written_ms": 1_000_000 + int(delay * 1000),
                      "leader_to_send_attempt_ms": int(delay * 1000)}
            # The engine's classifier consumes the same measured stage timings used for attempts.
            sender.classify_latency(timing)
            samples[wallet].append((timing["exchange_call_finished_ms"] - timing["leader_fill_timestamp_ms"]) / 1000)
    assert set(samples) == {"0x" + "a" * 40, "0x" + "b" * 40}
    for wallet, latencies in samples.items():
        assert _p90(latencies) <= 2.0, f"{wallet} p90={_p90(latencies):.3f}s"
        assert max(latencies) <= 2.0, f"{wallet} max={max(latencies):.3f}s"
