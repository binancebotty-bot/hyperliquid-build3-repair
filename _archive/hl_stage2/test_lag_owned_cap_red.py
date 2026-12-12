"""Regression checks for fill-proven ownership when the leader ledger lags."""
import csv
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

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
                _is_close_intent=core.SenderGateway._is_close_intent,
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
    def test_sleeve_lookup_requires_a_ledger(self):
        with self.assertRaisesRegex(RuntimeError, "_sleeve_now requires a ledger"):
            core.SenderGateway._sleeve_now(SimpleNamespace(ledger=None), make_exit_intent(1.0))

    def test_lagging_zero_sleeve_does_not_drop_fill_proven_close(self):
        self.assertEqual(plan(1.0, ledger_may_lag=True)[1], 1.0)

    def test_lagging_close_never_exceeds_fill_proven_owned_quantity(self):
        self.assertEqual(plan(2.0, ledger_may_lag=True)[1], 1.0)

    def test_current_ledger_control_keeps_sleeve_path(self):
        self.assertEqual(plan(0.5, ledger_may_lag=False, sleeve=1.0)[1], 0.5)

    def _flat_sleeve_gateway(self, cleared):
        return SimpleNamespace(
            ledger=LedgerStub(0.0, 5.0),
            owed=SimpleNamespace(clear=lambda w, c: cleared.append((w, c)), get=lambda *_: None),
            _fresh_exchange_net=lambda _coin: 5.0,
            _sleeve_now=lambda _intent: 0.0,
            _is_close_intent=core.SenderGateway._is_close_intent,
            _floor_wire_size=core.SenderGateway._floor_wire_size,
        )

    def _run_lag_plan(self, strict_value, cleared):
        g = self._flat_sleeve_gateway(cleared)
        g._held_resend = core.SenderGateway._held_resend.__get__(g, core.SenderGateway)
        saved = (core.SenderGateway._fill_proven_owned_strict, core.SenderGateway._fill_proven_owned)
        def strict(_self, _intent):
            self.assertEqual(cleared, [], "owed cleared before ownership was checked")
            return strict_value
        core.SenderGateway._fill_proven_owned_strict = strict
        core.SenderGateway._fill_proven_owned = lambda _self, _intent: 1.0 if strict_value is None else strict_value
        try:
            return core.SenderGateway._close_wire_plan(g, make_exit_intent(1.0), 1.0, 4, None, ledger_may_lag=True)
        finally:
            core.SenderGateway._fill_proven_owned_strict, core.SenderGateway._fill_proven_owned = saved

    def test_confirmed_zero_ownership_clears_flat_sleeve_owed_after_check(self):
        intent = make_exit_intent(1.0)
        wallet, coin = intent.fill.leader_wallet, intent.fill.coin
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fills_path = root / "live_fills.csv"
            owed_path = root / "owed.json"
            ledger = core.ManualLedger(root / "ledger.json")
            owed = core.OwedCloseQueue(owed_path)
            self.assertTrue(owed.add(wallet, coin, "SELL", 1.0, intent.intent_id,
                                     core.utc_now_ms(), held=True))
            with fills_path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=core.LIVE_FILL_FIELDS)
                writer.writeheader()
                for side in ("BUY", "SELL"):
                    writer.writerow({"leader_wallet": wallet, "coin": coin,
                                     "side": side, "fill_size": "1.0"})
            audit = Mock()
            exchange_net = Mock(return_value=0.0)
            g = SimpleNamespace(ledger=ledger, owed=owed, audit=audit,
                                _fresh_exchange_net=exchange_net)
            with patch.object(core, "LIVE_FILLS_CSV", fills_path):
                self.assertEqual(core.SenderGateway._fill_proven_owned_strict(g, intent), 0.0)
                self.assertEqual(ledger.wallet_coin_position(wallet, coin), 0.0)
                self.assertEqual(ledger.coin_net(coin), 0.0)
                core.SenderGateway._owed_stuck_check(g)
                core.SenderGateway._owed_stuck_check(g)
            exchange_net.assert_called_once_with(coin)
            self.assertIsNone(core.OwedCloseQueue(owed_path).get(wallet, coin))
            audit.append_reconciliation.assert_called_once()
            event, status = audit.append_reconciliation.call_args.args
            data = audit.append_reconciliation.call_args.kwargs
            self.assertEqual((event, status), ("OWED_HELD_CLEARED_SLEEVE_FLAT", "CLEARED"))
            self.assertEqual((data["leader_wallet"], data["coin"], data["intent_ids"]),
                             (wallet, coin, intent.intent_id))
            self.assertEqual(data["engine_can_send"], "False")

    def test_unknown_ownership_never_clears_owed(self):
        cleared = []
        result = self._run_lag_plan(None, cleared)
        self.assertEqual(cleared, [])
        self.assertEqual(result[1], 1.0)
    def test_missing_fills_file_is_unknown_and_keeps_owed(self):
        """Reviewer blocker: a deleted or absent live_fills.csv looks like a fresh install, so it must NOT prove zero."""
        saved = core.LIVE_FILLS_CSV
        core.LIVE_FILLS_CSV = Path(tempfile.mkdtemp(prefix="absent_fills_")) / "live_fills.csv"
        try:
            intent = make_exit_intent(1.0)
            self.assertIsNone(core.SenderGateway._fill_proven_owned_strict(self._stub(), intent))
            cleared = []
            g = self._flat_sleeve_gateway(cleared)
            g._held_resend = core.SenderGateway._held_resend.__get__(g, core.SenderGateway)
            for lag in (True, False):
                result = core.SenderGateway._close_wire_plan(g, intent, 1.0, 4, None, ledger_may_lag=lag)
                self.assertEqual(cleared, [], f"owed cleared on missing fills file (ledger_may_lag={lag})")
                self.assertIsNotNone(result)
        finally:
            core.LIVE_FILLS_CSV = saved

    def test_unreadable_existing_fills_file_never_clears_owed(self):
        intent = make_exit_intent(1.0)
        wallet, coin = intent.fill.leader_wallet, intent.fill.coin
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fills_path = root / "live_fills.csv"
            fills_path.write_text(",".join(core.LIVE_FILL_FIELDS) + "\n",
                                  encoding="utf-8")
            self.assertTrue(fills_path.is_file())

            owed_path = root / "owed.json"
            owed = core.OwedCloseQueue(owed_path)
            self.assertTrue(owed.add(wallet, coin, "SELL", 1.0,
                                     intent.intent_id, core.utc_now_ms(),
                                     held=True))
            ledger = core.ManualLedger(root / "ledger.json")
            audit = Mock()
            exchange_net = Mock(return_value=0.0)
            send_if_allowed = Mock()
            g = SimpleNamespace(ledger=ledger, owed=owed, audit=audit,
                                _fresh_exchange_net=exchange_net,
                                send_if_allowed=send_if_allowed)

            open_hits = []
            original_open = Path.open

            def fail_target_open(path, mode="r", *args, **kwargs):
                if Path(path) == fills_path and mode == "rb":
                    open_hits.append((Path(path), mode))
                    raise OSError("simulated live_fills read failure")
                return original_open(path, mode, *args, **kwargs)

            with patch.object(core, "LIVE_FILLS_CSV", fills_path), \
                    patch.object(Path, "open", new=fail_target_open):
                self.assertIsNone(
                    core.SenderGateway._fill_proven_owned_strict(g, intent)
                )
                core.SenderGateway._owed_stuck_check(g)

            self.assertEqual(open_hits, [(fills_path, "rb"), (fills_path, "rb")])
            self.assertIsNotNone(core.OwedCloseQueue(owed_path).get(wallet, coin))
            audit.append_reconciliation.assert_not_called()
            exchange_net.assert_not_called()
            send_if_allowed.assert_not_called()

    def _stub(self):
        return SimpleNamespace(
            _sleeve_now=lambda _intent: 0.0,
        )

if __name__ == "__main__":
    unittest.main(verbosity=2)
