"""Offline regression tests for exchange order slot reservation and cooldown pacing."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
_TEST_AUDIT_DIR = tempfile.mkdtemp(prefix="slot_pacing_test_")
os.environ["HL_LIVE_AUDIT_DIR"] = _TEST_AUDIT_DIR
os.environ["HL_LIVE_ENV_FILE"] = str(Path(_TEST_AUDIT_DIR) / "none.env")
os.environ["HL_LEADER_NETWORK"] = "testnet"
os.environ["HL_FOLLOWER_NETWORK"] = "testnet"

import HL_Live_Copy_Service_Core as core  # noqa: E402


class RecordingSenderGateway(core.SenderGateway):
    def __setattr__(self, name, value):
        if name == "_last_exchange_order_ms" and hasattr(self, "slot_reservations"):
            self.slot_reservations.append(value)
        super().__setattr__(name, value)


class FakeExchange:
    def __init__(self, clock=None):
        self.calls = []
        self.events = []
        self._lock = threading.Lock()
        self._clock = clock

    def order(self, *args, **kwargs):
        call_time = self._clock.now_ms() if self._clock else time.perf_counter_ns()
        with self._lock:
            self.calls.append((call_time, args, kwargs))
            self.events.append((call_time, "order"))
        return {"status": "ok"}

    def cancel(self, *args, **kwargs):
        with self._lock:
            self.cancels = getattr(self, "cancels", []) + [(args, kwargs)]
            self.events.append((time.perf_counter_ns(), "cancel"))
        return {"status": "ok"}


def sender_gateway():
    gateway = RecordingSenderGateway.__new__(RecordingSenderGateway)
    gateway.slot_reservations = []
    gateway.cfg = mock.Mock()
    gateway.cfg.send_mode_now.return_value = "ON"
    gateway._exchange_order_lock = threading.Lock()
    object.__setattr__(gateway, "_last_exchange_order_ms", 0)
    gateway._exchange_rate_limit_cooldown_until_ms = 0
    gateway.sender_key_invalid = ""
    gateway._note_sender_key_rejection = lambda response: None
    return gateway


class SlotReservationPacingTests(unittest.TestCase):
    def test_pac001_32_concurrent_wire_starts_respect_monotonic_gap(self):
        worker_count = 32
        gap_ms = 100
        now_ms = 100000
        gateway = sender_gateway()
        object.__setattr__(gateway, "_last_exchange_order_ms", now_ms)
        exchange = FakeExchange()
        start = threading.Barrier(worker_count + 1)
        errors = []

        def place_order():
            try:
                start.wait(timeout=3)
                gateway._place_order(exchange, "BTC", True, 1.0, 100.0, "Ioc", False)
            except Exception as exc:  # surfaced in the main test thread
                errors.append(exc)

        threads = [threading.Thread(target=place_order) for _ in range(worker_count)]
        with mock.patch.dict(os.environ, {"HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": str(gap_ms)}):
            for thread in threads:
                thread.start()
            start.wait(timeout=3)
            for thread in threads:
                thread.join(timeout=6)

        self.assertTrue(all(not thread.is_alive() for thread in threads), "order worker thread did not finish")
        self.assertEqual(errors, [])
        self.assertEqual(len(gateway.slot_reservations), worker_count)
        self.assertEqual(len(exchange.calls), worker_count)
        call_times = sorted(call[0] for call in exchange.calls)
        gaps_ms = [(right - left) / 1_000_000 for left, right in zip(call_times, call_times[1:])]
        self.assertTrue(all(gap >= gap_ms - 2 for gap in gaps_ms), f"wire starts compressed: {gaps_ms}")

    def test_pac002_32_wire_starts_keep_gap_during_rate_limit_cooldown(self):
        worker_count = 32
        gap_ms = 100
        gateway = sender_gateway()
        gateway._exchange_rate_limit_cooldown_until_ms = core.utc_now_ms() + 1000
        exchange = FakeExchange()
        start = threading.Barrier(worker_count + 1)
        errors = []

        def place_order():
            try:
                start.wait(timeout=3)
                gateway._place_order(exchange, "BTC", False, 1.0, 100.0, "Ioc", True)
            except Exception as exc:  # surfaced in the main test thread
                errors.append(exc)

        threads = [threading.Thread(target=place_order) for _ in range(worker_count)]
        with mock.patch.dict(os.environ, {"HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": str(gap_ms)}):
            for thread in threads:
                thread.start()
            start.wait(timeout=3)
            for thread in threads:
                thread.join(timeout=6)

        self.assertTrue(all(not thread.is_alive() for thread in threads), "order worker thread did not finish")
        self.assertEqual(errors, [])
        self.assertEqual(len(gateway.slot_reservations), worker_count)
        self.assertEqual(len(exchange.calls), worker_count)
        call_times = [call[0] for call in exchange.calls]
        call_gaps_ms = [(right - left) / 1_000_000 for left, right in zip(call_times, call_times[1:])]
        self.assertTrue(
            all(gap >= gap_ms - 2 for gap in call_gaps_ms),
            f"ordinary orders must respect the real wire gap during cooldown: {call_gaps_ms}",
        )

    def test_pac003_cancel_consumes_a_physical_pacing_slot(self):
        gap_ms = 100
        gateway = sender_gateway()
        exchange = FakeExchange()

        with mock.patch.dict(os.environ, {"HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": str(gap_ms)}):
            gateway._place_order(exchange, "BTC", True, 1.0, 100.0, "Ioc", False)
            gateway._cancel_order(exchange, "BTC", "123")
            gateway._place_order(exchange, "BTC", False, 1.0, 100.0, "Ioc", True)

        self.assertEqual(len(exchange.calls), 2)
        self.assertEqual(len(exchange.cancels), 1)
        self.assertEqual([kind for _, kind in exchange.events], ["order", "cancel", "order"])
        event_times = [stamp for stamp, _ in exchange.events]
        gaps_ms = [(right - left) / 1_000_000 for left, right in zip(event_times, event_times[1:])]
        self.assertTrue(all(gap >= gap_ms - 2 for gap in gaps_ms), f"cancel/order starts compressed: {gaps_ms}")

    def test_pac004_close_bypasses_queued_entry_gap(self):
        gateway = sender_gateway()
        exchange = FakeExchange()
        with mock.patch.dict(os.environ, {"HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": "1000"}):
            gateway._place_order(exchange, "BTC", True, 1.0, 100.0, "Ioc", False)
            started = time.monotonic()
            gateway._place_order(exchange, "BTC", False, 1.0, 100.0, "Ioc", True, lifecycle="EXIT")
        self.assertLess(time.monotonic() - started, 0.25, "close waited for the queued entry slot")
        self.assertEqual(len(exchange.calls), 2)

    def test_pac006_exit_and_reduce_rank_ahead_of_queued_entry(self):
        gap_ms = 350
        gateway = sender_gateway()
        gateway._exchange_order_condition = threading.Condition(gateway._exchange_order_lock)
        gateway._exchange_order_waiters = []
        gateway._exchange_order_sequence = 0
        gateway._last_exchange_order_monotonic = time.monotonic()
        exchange = FakeExchange()
        errors = []

        def entry():
            try:
                gateway._place_order(exchange, "BTC", True, 1.0, 100.0, "Ioc", False, lifecycle="ENTRY")
            except Exception as exc:
                errors.append(exc)

        with mock.patch.dict(os.environ, {"HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": str(gap_ms)}):
            worker = threading.Thread(target=entry)
            worker.start()
            deadline = time.monotonic() + 1
            while time.monotonic() < deadline:
                waiters = getattr(gateway, "_exchange_order_waiters", [])
                if waiters and waiters[0][0] == 1:
                    break
                time.sleep(0.001)
            self.assertTrue(waiters and waiters[0][0] == 1, "entry did not queue for its pacing slot")

            gateway._place_order(exchange, "BTC", False, 2.0, 100.0, "Ioc", True, lifecycle="exit")
            gateway._place_order(exchange, "BTC", False, 3.0, 100.0, "Ioc", True, lifecycle="reduce")
            worker.join(timeout=2)

        self.assertFalse(worker.is_alive(), "queued entry did not finish")
        self.assertEqual(errors, [])
        self.assertEqual([call[1][2] for call in exchange.calls], [2.0, 3.0, 1.0])

    def test_pac005_cancel_waiter_does_not_hold_slot_lock(self):
        gap_ms = 500
        gateway = sender_gateway()
        exchange = FakeExchange()
        with mock.patch.dict(os.environ, {"HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS": str(gap_ms)}):
            gateway._place_order(exchange, "BTC", True, 1.0, 100.0, "Ioc", False)
            errors = []
            worker = threading.Thread(target=lambda: gateway._cancel_order(exchange, "BTC", "123"))
            started = time.monotonic()
            worker.start()
            deadline = time.monotonic() + 1
            while time.monotonic() < deadline:
                condition = getattr(gateway, "_exchange_order_condition", None)
                if condition is not None and gateway._exchange_order_waiters:
                    break
                time.sleep(0.005)
            acquired = gateway._exchange_order_lock.acquire(timeout=0.25)
            if acquired:
                gateway._exchange_order_lock.release()
            worker.join(timeout=2)
        self.assertFalse(worker.is_alive(), "cancel worker did not finish")
        self.assertTrue(acquired, "cancel held the slot lock while waiting")
        self.assertEqual(errors, [])
        self.assertGreaterEqual((exchange.events[-1][0] - exchange.events[0][0]) / 1_000_000, gap_ms - 2)


if __name__ == "__main__":
    unittest.main()

