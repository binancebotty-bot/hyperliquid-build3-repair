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

    # CR-RO-01: a close that opposes the net and fits inside |net| is reduce-only.
    def test_CR_RO_01_opposing_within_net_is_reduce_only(self):
        s = make_self(exchange_net=10.0)
        ok = s._reduce_only_on_wire(make_close("SELL", 4.0), 4.0)
        record("CR_RO_01", ok is True)
        self.assertTrue(ok)

    # CR-RO-02: 31 Oct flip ruling. Owned close larger than the exchange net, ledger agrees with the exchange,
    # so the close must NOT be forced reduce-only (a reduce-only flip would be rejected and never close).
    def test_CR_RO_02_flip_close_with_agreeing_ledger_not_reduce_only(self):
        s = make_self(exchange_net=10.0)
        ok = s._reduce_only_on_wire(make_close("SELL", 12.0), 12.0)
        record("CR_RO_02", ok is False)
        self.assertFalse(ok)

    # CR-RO-03: when the ledger does not match the exchange, the close stays reduce-only (fail closed).
    def test_CR_RO_03_ledger_mismatch_stays_reduce_only(self):
        s = make_self(exchange_net=10.0, ledger_net=7.0)
        ok = s._reduce_only_on_wire(make_close("SELL", 12.0), 12.0)
        record("CR_RO_03", ok is True)
        self.assertTrue(ok)

    # CR-RO-04: MIS-TARGETED. Targets the netting-retry helper _reduce_only_on_wire, which is not the first-send path.
    # The first send (_close_wire_plan, ~line 6670-6700) returns reduce_only False when the net is unreadable, which
    # matches checklist line 9. This test does not test that path; it fails for a different reason. Retarget before use.
    def test_CR_RO_04_unreadable_exchange_not_reduce_only(self):
        s = make_self(exchange_net=10.0)
        s._persisted_exchange_positions = lambda: ({}, "SNAPSHOT_UNAVAILABLE")
        ok = s._reduce_only_on_wire(make_close("SELL", 12.0), 12.0)
        record("CR_RO_04", ok is False)
        self.assertFalse(ok)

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
