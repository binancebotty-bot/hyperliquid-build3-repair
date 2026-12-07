"""Regression checks for fill-proven ownership when the leader ledger lags."""
import csv
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as core


class LedgerStub:
    def __init__(self, signed_size, exchange_net):
        self.signed_size = signed_size
        self.exchange_net = exchange_net

    def coin_net(self, coin):
        return self.exchange_net

    signed_delta = core.ManualLedger.signed_delta


def make_exit_intent(size):
    fill = core.LeaderFill(
        "fill-lag-owned-cap", "leader", "PNUT", "SELL", 1.0, size, 1, "TEST"
    )
    return core.Intent(
        intent_id="intent-lag-owned-cap",
        fill=fill,
        copy_side="SELL",
        copy_size=size,
        copy_notional=size,
        wallet_mode="LIVE",
        copy_mode="fixed",
        decision="EXIT_ALLOWED",
        reason="EXIT",
        sleeve_id="leader|PNUT",
        position_id="position-lag-owned-cap",
        position_direction_before="LONG",
        wallet_position_before=1.0,
        coin_net_before=5.0,
        reduce_only_intended=True,
        reduce_only_sent_planned=True,
        notes="lifecycle=EXIT",
    )


def plan(size, ledger_may_lag, sleeve=0.0):
    with tempfile.TemporaryDirectory() as tmp:
        fills_path = Path(tmp) / "live_fills.csv"
        with fills_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=core.LIVE_FILL_FIELDS)
            writer.writeheader()
            writer.writerow({
                "leader_wallet": "leader", "coin": "PNUT", "side": "BUY", "fill_size": "1.0"
            })
        old_path = core.LIVE_FILLS_CSV
        core.LIVE_FILLS_CSV = fills_path
        try:
            g = SimpleNamespace(
                ledger=LedgerStub(sleeve, 5.0),
                owed=core.OwedCloseQueue(),
                _fresh_exchange_net=lambda coin: 5.0,
                _sleeve_now=lambda intent: sleeve,
                _reduce_only_for_intent=core.SenderGateway._reduce_only_for_intent,
                _floor_wire_size=core.SenderGateway._floor_wire_size,
            )
            if hasattr(core.SenderGateway, "_fill_proven_owned"):
                g._fill_proven_owned = core.SenderGateway._fill_proven_owned.__get__(g, core.SenderGateway)
            g._held_resend = core.SenderGateway._held_resend.__get__(g, core.SenderGateway)
            return core.SenderGateway._close_wire_plan(
                g, make_exit_intent(size), size, 4, None, ledger_may_lag=ledger_may_lag
            )
        finally:
            core.LIVE_FILLS_CSV = old_path


class LagOwnedCapTests(unittest.TestCase):
    def test_lagging_zero_sleeve_does_not_drop_fill_proven_close(self):
        self.assertEqual(plan(1.0, ledger_may_lag=True)[1], 1.0)

    def test_lagging_close_never_exceeds_fill_proven_owned_quantity(self):
        self.assertEqual(plan(2.0, ledger_may_lag=True)[1], 1.0)

    def test_current_ledger_control_keeps_sleeve_path(self):
        self.assertEqual(plan(0.5, ledger_may_lag=False, sleeve=1.0)[1], 0.5)

    def test_recovery_caller_reaches_fill_proven_planner_with_zero_sleeve(self):
        with tempfile.TemporaryDirectory() as tmp:
            fills_path = Path(tmp) / "live_fills.csv"
            with fills_path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=core.LIVE_FILL_FIELDS)
                writer.writeheader()
                writer.writerow({
                    "leader_wallet": "leader", "coin": "PNUT", "side": "BUY", "fill_size": "1.0"
                })
            old_path = core.LIVE_FILLS_CSV
            placements = []
            core.LIVE_FILLS_CSV = fills_path
            try:
                g = SimpleNamespace(
                    ledger=SimpleNamespace(
                        sleeve=lambda wallet, coin: {"signed_size": 0.0},
                        coin_net=lambda coin: 5.0,
                    ),
                    owed=core.OwedCloseQueue(),
                    _fresh_exchange_net=lambda coin: 5.0,
                    _sleeve_now=lambda intent: 0.0,
                    _reduce_only_for_intent=core.SenderGateway._reduce_only_for_intent,
                    _floor_wire_size=core.SenderGateway._floor_wire_size,
                    _exit_recovery_exists=lambda intent: False,
                    cfg=SimpleNamespace(master_switch_now=lambda: True),
                    _resolve_coin=lambda coin: {"ok": False},
                    _effective_symbol_min_notional=lambda resolved: 0.0,
                    _place_order=lambda *args: placements.append(args),
                    _parse_hl_response=lambda response: (False, "REJECTED", None, "test boundary"),
                    _recovery_intent_ids=set(),
                    _record_placed_order=lambda *args, **kwargs: None,
                    audit=SimpleNamespace(append_reconciliation=lambda *args, **kwargs: None),
                )
                g._close_wire_plan = core.SenderGateway._close_wire_plan.__get__(g, core.SenderGateway)
                core.SenderGateway._queue_exit_recovery_if_needed(
                    g, object(), "PNUT", make_exit_intent(1.0), 1.0, 1.0, {}, "IOC_NO_MATCH",
                    remainder=1.0, sz_dec=4,
                )
            finally:
                core.LIVE_FILLS_CSV = old_path
        self.assertEqual(len(placements), 1)
        self.assertEqual(placements[0][3], 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)