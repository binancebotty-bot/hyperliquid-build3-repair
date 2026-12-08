"""Run one harness file with the old reduce-only name restored as an alias (2026-12-08).

The fix batch renamed SenderGateway._reduce_only_for_intent to _reduce_only_on_wire(intent, size, exchange_required).
This runner sets SenderGateway._reduce_only_for_intent(intent) = _reduce_only_on_wire(intent, 1.0, False) when the old
name is missing, so older harnesses run unchanged. That alias means a close is never reduce-only unless the exchange
requires it (checklist line 9). No test file is edited.

Usage: HL_ENABLE_LIVE_SEND=0 python run_with_reduce_only_shim.py <harness>.py
"""
import os
import runpy
import sys

os.environ.setdefault("HL_ENABLE_LIVE_SEND", "0")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import HL_Live_Copy_Service_Core as core  # noqa: E402

SG = core.SenderGateway
if not hasattr(SG, "_reduce_only_for_intent") and hasattr(SG, "_reduce_only_on_wire"):
    SG._reduce_only_for_intent = staticmethod(lambda intent: SG._reduce_only_on_wire(intent, 1.0, False))

target = os.path.join(HERE, sys.argv[1])
src = open(target, encoding="utf-8", errors="replace").read()
if "import unittest" not in src and "\ndef test_" in src:
    import pytest  # pytest-style harness
    sys.exit(pytest.main(["-q", "-rA", target]))
sys.argv = [target]  # harnesses parse sys.argv (unittest.main); give them only their own name
try:
    runpy.run_path(target, run_name="__main__")
except SystemExit as exc:
    sys.exit(exc.code)
