"""Close-row behaviour tests (tests/close-rows-20261208). Run: python3 -I test_close_rows_behaviour_20261208.py

Per-leader, behaviour-level checks of the reduce-only decision for closes, against the
Boss rulings recorded 31 Oct (flip intended, reduce-only only when it opposes the exchange
net and fits inside |net|). Each test prints RESULT::<ROW>_PASS / _FAIL.
"""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("HL_LIVE_NETTING_AWARE_REDUCE_ONLY", "1")
import HL_Live_Copy_Service_Core as core

RESULTS = []


class LedgerStub:
    def __init__(self, net):
        self.net = net

    def coin_net(self, coin):
        return self.net

    signed_delta = core.ManualLedger.signed_delta


def make_self(exchange_net, ledger_net=None, persisted_reason=""):
    ledger_net = exchange_net if ledger_net is None else ledger_net
    s = SimpleNamespace(ledger=LedgerStub(ledger_net))
    exch = {"PNUT": exchange_net}
    s._persisted_exchange_positions = lambda: (exch, persisted_reason)
    s._reduce_only_on_wire = core.SenderGateway._reduce_only_on_wire.__get__(s, SimpleNamespace)
    s._reduce_only_for_intent = core.SenderGateway._reduce_only_for_intent
    return s


def make_close(side, size, leader_side_fill="SELL"):
    fill = core.LeaderFill("fill-rows", "leader", "PNUT", leader_side_fill, 1.0, size, 1, "TEST")
    return core.Intent(
        intent_id="intent-rows", fill=fill, copy_side=side, copy_size=size, copy_notional=size,
        wallet_mode="LIVE", copy_mode="fixed", decision="EXIT_ALLOWED", reason="EXIT",
        sleeve_id="leader|PNUT", position_id="pos-rows", position_direction_before="LONG",
        wallet_position_before=size, coin_net_before=5.0, reduce_only_intended=True,
        reduce_only_sent_planned=True, notes="lifecycle=EXIT",
    )


def record(row, ok):
    RESULTS.append((row, ok))
    print(f"RESULT::{row}_{'PASS' if ok else 'FAIL'}")


class CloseRowBehaviour(unittest.TestCase):
    def tearDown(self):
        pass

    # CR-RO-01 (checklist line 9, supersedes 31 Oct): closes are NOT reduce-only except where the exchange
    # requires it. Netting must not set reduce-only. Engine currently returns True: FAULT, expected to FAIL.
    def test_CR_RO_01_opposing_within_net_not_reduce_only_by_netting(self):
        s = make_self(exchange_net=10.0)
        ok = s._reduce_only_on_wire(make_close("SELL", 4.0), 4.0)
        record("CR_RO_01", ok is False)
        self.assertFalse(ok)

    # CR-RO-02: 31 Oct flip ruling. Owned close larger than the exchange net, ledger agrees with the exchange,
    # so the close must NOT be forced reduce-only (a reduce-only flip would be rejected and never close).
    def test_CR_RO_02_flip_close_with_agreeing_ledger_not_reduce_only(self):
        s = make_self(exchange_net=10.0)
        ok = s._reduce_only_on_wire(make_close("SELL", 12.0), 12.0)
        record("CR_RO_02", ok is False)
        self.assertFalse(ok)

    # CR-RO-03 (line 9): ledger/exchange mismatch must not force reduce-only; the owned size goes out and the
    # mismatch is reported. Engine currently returns True: FAULT, expected to FAIL.
    def test_CR_RO_03_ledger_mismatch_not_reduce_only(self):
        s = make_self(exchange_net=10.0, ledger_net=7.0)
        ok = s._reduce_only_on_wire(make_close("SELL", 12.0), 12.0)
        record("CR_RO_03", ok is False)
        self.assertFalse(ok)

    # CR-RO-04 (line 9): unreadable net -> owned size, NOT reduce-only. Retargeted to the FIRST-SEND path
    # (_close_wire_plan), not the netting-retry helper. Owned-size helper stubbed so only the reduce-only flag is tested.
    def test_CR_RO_04_unreadable_net_first_send_not_reduce_only(self):
        from types import SimpleNamespace as NS
        me = NS(_sleeve_now=lambda *a: 1000.0, owed=NS(clear=lambda *a: None, get=lambda *a: None),
                _with_owed_drain=lambda *a, **k: a[2], _held_resend=lambda *a, **k: 0.0,
                _settle_owed_drain=lambda *a, **k: None, ledger=LedgerStub(10.0),
                cfg=NS(wallet_mode=lambda w: "ON", send_mode_now=lambda: "ON"),
                _reduce_only_for_intent=lambda i: True,
                _persisted_exchange_positions=lambda: ({}, "exchange snapshot unavailable"),
                _fresh_exchange_net=lambda coin: None,
                _floor_wire_size=lambda s, d: round(s, d),
                _owe_close_excess=lambda *a: None,
                _sole_sleeve_on_coin=lambda i: True,
                _fill_proven_owned=lambda i: 10.0)
        intent = core.Intent(
            intent_id="intent-rows-04", fill=core.LeaderFill("f4", "leader", "PNUT", "SELL", 1.0, 10.0, 1, "T"),
            copy_side="SELL", copy_size=10.0, copy_notional=10.0, wallet_mode="LIVE", copy_mode="fixed",
            decision="EXIT_ALLOWED", reason="EXIT", sleeve_id="leader|PNUT", position_id="pos-04",
            position_direction_before="LONG", wallet_position_before=10.0, coin_net_before=10.0,
            reduce_only_intended=True, reduce_only_sent_planned=True, notes="lifecycle=EXIT")
        os.environ["HL_LIVE_CLOSE_TO_TARGET"] = "1"
        ro, size, _skip = core.SenderGateway._close_wire_plan(me, intent, 10.0, 2, lambda s: True, {}, False)
        record("CR_RO_04", ro is False)
        self.assertFalse(ro, f"unreadable net sent reduce-only: size={size}")

    # CR-RO-05: an entry is never reduce-only.
    def test_CR_RO_05_entry_never_reduce_only(self):
        s = make_self(exchange_net=10.0)
        ent = make_close("BUY", 4.0)
        ent.reduce_only_intended = False
        ent.notes = "lifecycle=ENTRY"
        ent.reason = "ENTRY"
        ok = s._reduce_only_on_wire(ent, 4.0)
        record("CR_RO_05", ok is False)
        self.assertFalse(ok)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CloseRowBehaviour)
    res = unittest.TextTestRunner(verbosity=0).run(suite)
    print(f"TOTAL={res.testsRun} FAILED={len(res.failures) + len(res.errors)}")
    sys.exit(0 if res.wasSuccessful() else 1)
