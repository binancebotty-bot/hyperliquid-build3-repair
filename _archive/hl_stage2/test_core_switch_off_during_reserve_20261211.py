#!/usr/bin/env python3
"""P0 item 4 (Astra audit 3aa3243c): the send switch set to OFF while the order is waiting for its exchange slot must still
stop the order. SenderGateway._place_order checks send_mode_now() once (core ~6018-6022), then waits in
_reserve_exchange_order_slot (~6023), then calls exchange.order (~6028) with no re-check.
Red first: a FAIL here proves the fault. A PASS means the engine re-checks after the wait.
INVARIANT: P0 item 4, coordinator 20261211 13:59Z; send switch OFF means nothing is sent (CLAUDE.md / project invariant 6).
Run: HL_LIVE_ENV_FILE=/nonexistent python -u test_core_switch_off_during_reserve_20261211.py"""
import os, sys
import unittest
import unittest.mock
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("HL_LIVE_ENV_FILE", "/nonexistent")
os.environ.setdefault("HL_LEADER_NETWORK", "testnet")
os.environ.setdefault("HL_FOLLOWER_NETWORK", "testnet")
import HL_Live_Copy_Service_Core as core  # noqa: E402


class SwitchOffDuringReserve(unittest.TestCase):
    def test_off_set_during_reserve_wait_sends_nothing(self):
        gw = object.__new__(core.SenderGateway)
        state = {"mode": "ON"}
        cfg = unittest.mock.Mock()
        cfg.send_mode_now = lambda: state["mode"]
        gw.cfg = cfg
        gw.ledger = None

        def reserve_then_operator_turns_off(paced=True):
            state["mode"] = "OFF"  # the operator sets the switch OFF while this order waits for its slot
            return 0

        gw._reserve_exchange_order_slot = reserve_then_operator_turns_off
        exchange = unittest.mock.Mock()
        exchange.order = unittest.mock.Mock(return_value={"status": "ok", "response": {"type": "order", "data": {"statuses": []}}})
        with unittest.mock.patch.object(core, "FOLLOWER_NETWORK", "testnet"):
            try:
                gw._place_order(exchange, "BTC", True, 1.0, 10.0, "Ioc", False, {}, lifecycle="ENTRY")
            except Exception:
                pass  # refusal by an exception is acceptable; sending is not
        self.assertFalse(exchange.order.called,
                         "switch went OFF while the order waited for its slot, but exchange.order was still called")


if __name__ == "__main__":
    unittest.main(verbosity=2)
