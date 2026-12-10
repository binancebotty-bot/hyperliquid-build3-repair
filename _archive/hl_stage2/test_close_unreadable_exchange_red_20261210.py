#!/usr/bin/env python3
"""Review finding (12-10, HIGH): _pre_send_ownership_gate blocked EVERY lifecycle when the exchange read was unreadable
(OWNERSHIP_GATE_MISSING_EXCHANGE_PROOF), so an unreadable snapshot could hold a CLOSE. Boss checklist line 9: closes are never
blocked by an unreadable exchange read; they are sized from the owned sleeve. Entries and adds may still hold while unreadable.
Run: python test_close_unreadable_exchange_red_20261210.py   # no network, no orders
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = Path(tempfile.mkdtemp(prefix="close_unreadable_"))
os.environ.update({"HL_LIVE_AUDIT_DIR": str(TMP), "HL_LIVE_ENV_FILE": "/nonexistent",
                   "HL_LIVE_CONFIG_FILE": str(TMP / "live_config.json"), "HL_LIVE_WS_ENABLED": "0"})
import _test_isolation  # noqa: F401,E402
import HL_Live_Copy_Service_Core as c  # noqa: E402

W = "0x" + "d" * 40


class UnreadableExchangeNeverBlocksAClose(unittest.TestCase):
    def _gateway(self, led):
        gw = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), ledger=led)
        gw._persisted_exchange_positions = lambda: ({}, "EXCHANGE_SNAPSHOT_UNREADABLE")
        gw._audit_proof_block_reason = lambda: ""
        return gw

    def _owned_long(self):
        led = c.ManualLedger(path=TMP / f"led_{c.utc_now_ms()}.json")
        led.sleeve(W, "BTC")["signed_size"] = 1.0
        led._recompute_net(led.data)
        return led

    def test_close_of_an_owned_sleeve_passes_an_unreadable_exchange_read(self):
        led = self._owned_long()
        fill = c.LeaderFill("red-close", W, "BTC", "SELL", 100.0, 1.0, c.utc_now_ms(), "TEST", 0, {"startPosition": "1"})
        intent = c.IntentBuilder(c.ConfigManager(), led).build(fill)
        self.assertIn(c.classify_send_lifecycle(intent), {"EXIT", "REDUCE"}, intent.reason)
        ok, block = self._gateway(led)._pre_send_ownership_gate(intent)
        self.assertTrue(ok, f"a close of an owned sleeve was blocked by an unreadable exchange read: {block}")

    def test_entry_still_holds_while_exchange_read_is_unreadable(self):
        led = c.ManualLedger(path=TMP / f"led_entry_{c.utc_now_ms()}.json")
        fill = c.LeaderFill("red-entry", W, "BTC", "BUY", 100.0, 1.0, c.utc_now_ms(), "TEST", 0, {"startPosition": "0"})
        intent = c.IntentBuilder(c.ConfigManager(), led).build(fill)
        self.assertEqual(c.classify_send_lifecycle(intent), "ENTRY", intent.reason)
        ok, block = self._gateway(led)._pre_send_ownership_gate(intent)
        self.assertFalse(ok)
        self.assertEqual(block.get("status"), "OWNERSHIP_GATE_MISSING_EXCHANGE_PROOF", block)


if __name__ == "__main__":
    unittest.main()
