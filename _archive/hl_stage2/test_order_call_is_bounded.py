#!/usr/bin/env python3
"""The physical order call must be bounded, and a timeout must be a named fact.

The installed hyperliquid SDK passes Exchange(timeout=...) straight to requests.post(timeout=...), and its default is
None - an unbounded call. A hung order call wedges the worker with no error and no terminal row: exactly the shape of
the 263 orphaned pending_send attempts. This pins both halves: the client is constructed with a bound, and a timeout is
recorded as SEND_TIMEOUT_UNPROVEN (bounded call, exchange state unknown) rather than as a generic exception.
"""
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="order_timeout_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent", "HL_LIVE_WS_ENABLED": "0",
                   "HL_LIVE_LIQ_PARITY": "0", "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet"})
sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as core

R = []


def check(n, ok, d=""):
    R.append(bool(ok))
    print("RESULT::%s_%s%s" % (n, "PASS" if ok else "FAIL", (" | " + str(d)) if d and not ok else ""))


# 1. The classifier names a timeout distinctly.
check("TIMEOUT_ERROR_NAMED", core._send_exception_state(TimeoutError("x")) == ("SEND_TIMEOUT_UNPROVEN", "SEND_TIMEOUT"),
      core._send_exception_state(TimeoutError("x")))


class _NamedTimeout(Exception):
    pass


check("SDK_TIMEOUT_CLASS_NAMED", core._send_exception_state(_NamedTimeout("read timed out")) ==
      ("SEND_TIMEOUT_UNPROVEN", "SEND_TIMEOUT"), core._send_exception_state(_NamedTimeout("read timed out")))
check("GENERIC_ERROR_STAYS_GENERIC", core._send_exception_state(RuntimeError("boom")) ==
      ("BLOCKED_SEND_EXCEPTION", "SEND_EXCEPTION"), core._send_exception_state(RuntimeError("boom")))

# 2. The exchange client is constructed with a bound, and the operator can change it.
led = core.ManualLedger(path=TMP / "led.json")
g = core.SenderGateway(core.ConfigManager(), core.AuditLogWriter(), led)
g._get_account = lambda Account, key: object()
g._tune_exchange_pool = lambda ex: None
captured = {}


class _FakeExchange:
    def __init__(self, account, **kwargs):
        captured.clear()
        captured.update(kwargs)


os.environ.pop("HL_LIVE_ORDER_TIMEOUT_SEC", None)
g._get_exchange_client(object, _FakeExchange, "privkey", "https://api.test", "0x" + "1" * 40, None)
check("CLIENT_CONSTRUCTED_WITH_TIMEOUT", isinstance(captured.get("timeout"), (int, float)) and captured["timeout"] > 0,
      captured)
check("DEFAULT_BOUND_IS_10S", captured.get("timeout") == 10.0, captured.get("timeout"))

os.environ["HL_LIVE_ORDER_TIMEOUT_SEC"] = "4.5"
g._exchange_cache.clear()
g._get_exchange_client(object, _FakeExchange, "privkey", "https://api.test", "0x" + "1" * 40, None)
check("OPERATOR_CAN_SET_THE_BOUND", captured.get("timeout") == 4.5, captured.get("timeout"))

os.environ["HL_LIVE_ORDER_TIMEOUT_SEC"] = "0"
g._exchange_cache.clear()
g._get_exchange_client(object, _FakeExchange, "privkey", "https://api.test", "0x" + "1" * 40, None)
check("ZERO_IS_CLAMPED_NOT_UNBOUNDED", captured.get("timeout") == 1.0, captured.get("timeout"))
os.environ.pop("HL_LIVE_ORDER_TIMEOUT_SEC", None)

print("TOTAL=%d FAILED=%d" % (len(R), R.count(False)))
sys.exit(1 if R.count(False) else 0)
