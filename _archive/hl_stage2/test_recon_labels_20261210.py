#!/usr/bin/env python3
"""Recon labels (coordinator rule 10 Dec 09:19Z): an exchange holding with no engine order or fill behind it shows nothing.
An engine-booked order that filled but is missing from the ledger goes red. known_external_coins is not read.
Red-first. Run: python -m pytest -q test_recon_labels_20261210.py"""
import os, sys, json, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = tempfile.mkdtemp(prefix="recon_labels_")
os.environ.update({"HL_LIVE_AUDIT_DIR": TMP, "HL_LIVE_ENV_FILE": os.path.join(TMP, "missing.env"), "HL_LIVE_WS_ENABLED": "0"})
import _test_isolation  # noqa: E402,F401
import HL_Live_Copy_Service_Core as c  # noqa: E402


def recon(ledger_by_coin):
    led = SimpleNamespace(data={"by_coin_net": {k: {"signed_size": v} for k, v in ledger_by_coin.items()}},
                          coin_net=lambda k: ledger_by_coin.get(k, 0.0))
    audit = mock.MagicMock()
    return c.ExchangeReconciler(led, audit), audit


def mismatch_coins(audit):
    return {call.kwargs.get("coin") for call in audit.append_reconciliation.call_args_list
            if call.args and call.args[1] == "LEDGER_EXCHANGE_NET_MISMATCH"}


class ReconLabelsTest(unittest.TestCase):
    def test_unrelated_exchange_position_shows_nothing(self):
        rec, audit = recon({})
        with mock.patch.object(c, "send_attempt_rows", return_value=[]):
            rec.compare_snapshot({"positions_by_coin": {"PLTR": 5.0}})
        self.assertEqual(mismatch_coins(audit), set(), "an outside holding with no engine order must not go red")
        self.assertNotIn("KNOWN_EXTERNAL_POSITION_LEFT_ALONE", str(audit.mock_calls))

    def test_engine_order_that_filled_but_is_missing_from_ledger_goes_red(self):
        rec, audit = recon({})
        row = {"coin": "ETH", "exchange_order_id": "12345", "status": "ORDER_FILLED"}
        with mock.patch.object(c, "send_attempt_rows", return_value=[row]):
            rec.compare_snapshot({"positions_by_coin": {"ETH": 0.5}})
        self.assertEqual(mismatch_coins(audit), {"ETH"}, "an engine-booked fill missing from the ledger must go red")


if __name__ == "__main__":
    unittest.main()
