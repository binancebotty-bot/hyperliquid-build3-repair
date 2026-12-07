"""Stuck pending-exit and standing-order health alarm regressions."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = tempfile.mkdtemp(prefix="stuck_guard_alarm_")
os.environ.update({
    "HL_LIVE_AUDIT_DIR": TMP,
    "HL_LIVE_ENV_FILE": os.path.join(TMP, "missing.env"),
    "HL_LIVE_MOCK_SEND": "1",
    "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
})
import HL_Copy_App_SSOT as ui
import HL_Live_Copy_Service_Core as engine


class StuckGuardAlarmTest(unittest.TestCase):
    def health_from_engine_state(self, age_ms, label, now_ms):
        sender = SimpleNamespace(
            _pending_exit_lock=__import__("threading").Lock(),
            _pending_exit_guard={},
            _resting_lock=__import__("threading").RLock(),
            _standing_closes={},
        )
        if label.startswith("intent "):
            intent_id = label.removeprefix("intent ")
            sender._pending_exit_guard[("sleeve:wallet-a:BTC", intent_id)] = {
                "ts_ms": now_ms - age_ms, "intent_id": intent_id, "in_flight": True,
            }
        else:
            sleeve = label.removeprefix("sleeve ")
            sender._standing_closes[sleeve] = {
                "placed_ms": now_ms - age_ms, "intent_id": "exit-standing-1",
            }
        guard_state = engine.ServiceStateWriter.active_exit_guard_state(sender, now_ms)
        summary = engine.CycleSummary(**guard_state)
        writer = engine.ServiceStateWriter()
        writer._write_core_state = lambda *_args: None
        writer._write_now(summary, SimpleNamespace(export=lambda: {}, flush_jsonl=lambda: None), None)
        state = engine.load_json(engine.SERVICE_STATE_FILE, {})
        return ui._build_health_summary(state, {"status": "GREEN", "available": True}, now_ms=now_ms)

    def test_pending_exit_guard_over_five_minutes_reports_red_and_intent(self):
        now_ms = int(ui.time.time() * 1000)
        health = self.health_from_engine_state(300001, "intent exit-btc-17", now_ms)
        self.assertEqual(health["level"], "red")
        self.assertIn("exit-btc-17", health["text"])

    def test_standing_order_over_five_minutes_reports_red(self):
        now_ms = int(ui.time.time() * 1000)
        health = self.health_from_engine_state(300001, "sleeve wallet-a:BTC", now_ms)
        self.assertEqual(health["level"], "red")
        self.assertIn("wallet-a:BTC", health["text"])

    def test_pending_exit_guard_under_five_minutes_is_not_red(self):
        now_ms = int(ui.time.time() * 1000)
        health = self.health_from_engine_state(299999, "intent exit-btc-17", now_ms)
        self.assertNotEqual(health["level"], "red")

    def test_alarm_reports_without_blocking_close_send(self):
        now_ms = int(ui.time.time() * 1000)
        health = self.health_from_engine_state(300001, "intent exit-btc-17", now_ms)
        self.assertEqual(health["level"], "red")
        sender = object.__new__(engine.SenderGateway)
        sender.cfg = SimpleNamespace(master_switch_now=lambda: True, send_mode_now=lambda: "ON", liq_parity_enabled=lambda: False)
        sender.ledger = SimpleNamespace(wallet_coin_position=lambda _wallet, _coin: -10.0)
        sender.sender_key_invalid = ""
        sender._resting_lock = __import__("threading").RLock()
        sender._standing_closes = {}
        sender._pending_exit_guard = {}
        sender._pending_exit_lock = __import__("threading").Lock()
        sender._pending_exit_process_id = "current-process"
        sender.leader_reduced_since = lambda _fill: 0
        sender._pre_send_ownership_gate = lambda _intent: (True, {})
        sender.liq_parity_block = lambda _intent: None
        sender._base_timing = lambda _intent: {}
        sender._append_mock_attempt = lambda *_args: None
        sender._append_local_block_reconciliation = lambda *_args: None
        sender._fresh_exchange_net = lambda _coin: None
        sender.audit = SimpleNamespace(append_reconciliation=lambda *_args, **_kwargs: None)
        wallet = "0x" + "a" * 40
        fill = engine.LeaderFill("fill-close", wallet, "BTC", "BUY", 100.0, 1.0, now_ms, "TEST")
        intent = engine.Intent("close-next", fill, "BUY", 1.0, 100.0, "ON", "fixed", "EXIT_ALLOWED", "",
                               f"sleeve:{wallet}:BTC", "position-1", "SHORT", -10.0, -10.0,
                               False, False, now_ms, "lifecycle=EXIT")
        with patch.dict(os.environ, {"HL_LIVE_MOCK_SEND": "1"}):
            self.assertEqual(sender.send_if_allowed(intent), (True, "MOCK_ORDER_SENT"))


if __name__ == "__main__":
    unittest.main()
