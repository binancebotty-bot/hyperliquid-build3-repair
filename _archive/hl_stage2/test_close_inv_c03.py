"""A pure EXIT close needs no extra margin-mode change before it is sent."""
from __future__ import annotations

import os
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.update({
    "HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(prefix="close_inv_c03_", dir=os.environ.get("TMPDIR")),
    "HL_LIVE_ENV_FILE": "missing.env",
    "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
})

import HL_Live_Copy_Service_Core as c

WALLET = "0x" + "a" * 40


class PureCloseMarginTest(unittest.TestCase):
    def test_pure_exit_sends_without_margin_mode_change(self):
        fill = c.LeaderFill("pure-close", WALLET, "BTC", "SELL", 100.0, 1.0,
                            c.utc_now_ms(), "TEST")
        intent = c.Intent("pure-close-intent", fill, "SELL", 1.0, 100.0, "ON", "fixed",
                          "EXIT_ALLOWED", "EXIT", f"sleeve:{WALLET}:BTC", "position-1",
                          "LONG", 1.0, 1.0, True, True, c.utc_now_ms(), "lifecycle=EXIT;")
        sender = object.__new__(c.SenderGateway)
        sender.cfg = SimpleNamespace(
            master_switch_now=lambda: True,
            send_mode_now=lambda: "ON",
            liq_parity_enabled=lambda: False,
        )
        sender.ledger = SimpleNamespace(wallet_coin_position=lambda _wallet, _coin: 1.0)
        sender.sender_key_invalid = ""
        sender._meta_cache = {}
        sender._margin_mode_done = set()
        sender._copy_leverage = lambda _coin: (3, 10)
        sender._is_isolated_only = lambda _coin: False
        sender._pending_exit_guard = {}
        sender._pending_exit_lock = threading.Lock()
        sender._resting_lock = threading.RLock()
        sender._standing_closes = {}
        sender._pre_send_ownership_gate = lambda _intent: (True, {})
        sender._pending_exit_blocked = lambda _intent: (False, "")
        sender._mark_pending_exit = lambda _intent: None
        sender._clear_pending_exit = lambda _intent: None
        sender._reduce_only_for_intent = lambda _intent: True
        sender._base_timing = lambda _intent: {}
        sender._append_mock_attempt = lambda *_args: None
        sender._append_local_block_reconciliation = lambda *_args: None
        sender.audit = SimpleNamespace(append_reconciliation=lambda *_args, **_kwargs: None)

        class MarginUnavailableExchange:
            calls = 0

            def update_leverage(self, *_args):
                self.calls += 1
                raise RuntimeError("insufficient margin")

        exchange = MarginUnavailableExchange()
        margin_result = sender._ensure_margin_mode(exchange, "BTC", intent, "EXIT", {})
        with patch.dict(os.environ, {"HL_LIVE_MOCK_SEND": "1"}):
            result = sender.send_if_allowed(intent)

        self.assertEqual(c.classify_send_lifecycle(intent), "EXIT")
        self.assertEqual(exchange.calls, 0)
        self.assertIsNone(margin_result)
        self.assertEqual(result, (True, "MOCK_ORDER_SENT"))


if __name__ == "__main__":
    unittest.main()
