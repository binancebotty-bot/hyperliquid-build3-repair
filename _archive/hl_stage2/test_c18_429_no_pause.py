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
from types import SimpleNamespace
from unittest import mock

_test_env = {"HL_LIVE_ENV_FILE": "/nonexistent", "HL_LEADER_NETWORK": "testnet", "HL_FOLLOWER_NETWORK": "testnet"}
_old_env = {key: os.environ.get(key) for key in _test_env}
for _key, _value in _test_env.items():
    if _key == "HL_LIVE_ENV_FILE":
        os.environ.setdefault(_key, _value)
    else:
        os.environ[_key] = _value
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import HL_Live_Copy_Service_Core as core  # noqa: E402
for _key, _value in _old_env.items():
    if _value is None:
        os.environ.pop(_key, None)
    else:
        os.environ[_key] = _value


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

    def test_rate_limit_recovery_waits_for_its_429_cooldown(self):
        gateway = object.__new__(core.SenderGateway)
        gateway._exchange_rate_limit_cooldown_until_ms = 9000
        gateway.audit = mock.Mock()
        gateway._pre_exchange_asset_safety = mock.Mock(return_value=(True, {}))
        gateway._format_limit_px = mock.Mock(return_value=10.0)
        gateway._fetch_all_mids = mock.Mock(return_value={"BTC": 10.0})  # a real mid is needed: no accurate mid = no send (tolerance ruling, line 7292)
        gateway._already_resting_block = mock.Mock(return_value=None)
        gateway._place_order = mock.Mock(return_value={})
        gateway._parse_hl_response = mock.Mock(return_value=(True, "ORDER_FILLED", "1", ""))
        fill = SimpleNamespace(timestamp_ms=1000, leader_wallet="wallet", leader_fill_id="fill", coin="BTC", price=10.0)
        intent = SimpleNamespace(
            notes="lifecycle=ENTRY", reason="ENTRY", wallet_position_before=0, copy_side="BUY", copy_size=1.0,
            fill=fill, intent_id="intent",
        )
        sleeps = []
        with mock.patch.dict(os.environ, {"HL_LIVE_ENTRY_ADD_RATE_LIMIT_RECOVERY_MAX_AGE_MS": "0"}):
            with mock.patch.object(core, "utc_now_ms", return_value=1000):
                with mock.patch.object(core.time, "sleep", side_effect=sleeps.append):
                    result = gateway._entry_add_rate_limit_recovery(
                        mock.Mock(), "BTC", intent, 2, 1.0, 10.0, 10.0, "429", {}, {},
                    )
        self.assertIsNotNone(result)
        self.assertEqual(sleeps, [8.0], "only the retry waits out the active 429 cooldown")
        gateway._place_order.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
