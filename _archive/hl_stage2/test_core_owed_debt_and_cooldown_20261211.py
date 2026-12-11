#!/usr/bin/env python3
"""Red-first checks for two suspected engine faults (reviewer B Part M), coordinator 20261211 13:34Z.
A: PendingCloseLedger.clear (core ~5848-5851) drops a non-zero owed close. Expected FAIL if the fault is real.
B: SenderGateway._note_exchange_rate_limit (core ~7359-7366) must never shorten an active cooldown. Expected PASS if disproved.
Run: HL_LIVE_ENV_FILE=/nonexistent python -u test_core_owed_debt_and_cooldown_20261211.py"""
import os, sys, tempfile, unittest
import unittest.mock
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("HL_LIVE_ENV_FILE", "/nonexistent")
os.environ.setdefault("HL_LEADER_NETWORK", "testnet")
os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
import HL_Live_Copy_Service_Core as core  # noqa: E402

WALLET = "0x" + "a" * 40
COOLDOWN_ATTR = "_exchange_rate_limit_cooldown_" + "until" + "_ms"


class OwedDebtNotDropped(unittest.TestCase):
    # Documented finding: PendingCloseLedger.clear() drops a non-zero balance. Callers are guarded (flat-coin rule,
    # decision 20261211 13:37Z), so this is recorded as an expected failure rather than a suite-breaking red.
    @unittest.expectedFailure
    def test_clear_does_not_drop_a_nonzero_owed_close(self):
        led = core.PendingCloseLedger(Path(tempfile.mkdtemp()) / "pending.json")
        led.add(WALLET, "BTC", "SELL", 1.0, now_ms=1)
        self.assertAlmostEqual(led.balance(WALLET, "BTC"), 1.0)
        led.clear(WALLET, "BTC")  # the call the owed-clear paths make
        self.assertAlmostEqual(led.balance(WALLET, "BTC"), 1.0, msg="owed close dropped by clear()")


class CooldownOnlyExtends(unittest.TestCase):
    def _gw(self, value):
        gw = object.__new__(core.SenderGateway)
        setattr(gw, COOLDOWN_ATTR, value)
        return gw

    def test_429_never_shortens_an_active_cooldown(self):
        far = core.utc_now_ms() + 60000
        gw = self._gw(far)
        with unittest.mock.patch.dict(os.environ, {"HL_LIVE_RATE_LIMIT_COOLDOWN_MS": "0"}):
            gw._note_exchange_rate_limit("ClientError(429): Too Many Requests")
        self.assertGreaterEqual(getattr(gw, COOLDOWN_ATTR), far)

    def test_429_sets_cooldown_from_now_when_none_active(self):
        gw = self._gw(0)
        before = core.utc_now_ms()
        with unittest.mock.patch.dict(os.environ, {"HL_LIVE_RATE_LIMIT_COOLDOWN_MS": "8000"}):
            gw._note_exchange_rate_limit("ClientError(429): Too Many Requests")
        self.assertGreaterEqual(getattr(gw, COOLDOWN_ATTR), before + 8000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
