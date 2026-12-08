#!/usr/bin/env python3
"""C18: a 429 / rate-limit response never pauses LATER entries. Red-first.

Drives the engine's real slot reservation (SenderGateway._reserve_exchange_order_slot) after a real 429 note.
A later entry must get a slot at about 'now' (the normal min gap), not at the end of the 429 cooldown.
A FAIL here is a FINDING about the engine (no engine edits in this task).

Run (from _archive/hl_stage2):  HL_LIVE_ENV_FILE=/nonexistent python -u test_c18_429_no_pause.py
"""
from __future__ import annotations

import os
import sys
import threading
import unittest

os.environ.setdefault("HL_LIVE_ENV_FILE", "/nonexistent")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import HL_Live_Copy_Service_Core as core  # noqa: E402


class LaterEntryAfter429(unittest.TestCase):
    def test_later_entry_not_paused_by_429(self):
        gw = object.__new__(core.SenderGateway)
        gw._exchange_order_lock = threading.RLock()
        gw._last_exchange_order_ms = 0
        gw._exchange_rate_limit_cooldown_until_ms = 0
        gw._note_exchange_rate_limit("ClientError(429): Too Many Requests")
        now = core.utc_now_ms()
        slot = gw._reserve_exchange_order_slot()
        gap = int(os.getenv("HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS", "250"))
        self.assertLessEqual(
            slot - now, gap + 50,
            f"later entry pushed back {slot - now} ms by the 429 (cooldown {core.fnum(os.getenv('HL_LIVE_RATE_LIMIT_COOLDOWN_MS'), 8000)} ms)",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
