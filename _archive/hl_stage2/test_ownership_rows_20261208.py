"""Behaviour tests for ownership / sleeve / ledger persistence rows (2026-12-08).

Run: HL_ENABLE_LIVE_SEND=0 python -m unittest -v test_ownership_rows_20261208
No network, no keys. Uses temp ledger files only. A FAIL is a real fault; the engine is not changed.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("HL_ENABLE_LIVE_SEND", "0")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import HL_Live_Copy_Service_Core as core  # noqa: E402

WA = "0x" + "a1" * 20
WB = "0x" + "b2" * 20


def _intent(wallet, side, size, n, lifecycle):
    fill = core.LeaderFill(f"lf-{n}", wallet, "PNUT", side, 100.0, size, core.utc_now_ms(), "TEST")
    return core.Intent(
        intent_id=f"int-{n}", fill=fill, copy_side=side, copy_size=size, copy_notional=size * 100.0,
        wallet_mode="LIVE", copy_mode="fixed", decision="ENTRY_ALLOWED", reason=lifecycle,
        sleeve_id=f"{wallet}|PNUT", position_id="", position_direction_before="", wallet_position_before=0.0, coin_net_before=0.0,
        reduce_only_intended=False, reduce_only_sent_planned=False, notes=f"lifecycle={lifecycle}",
    )


class OwnershipLedgerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "manual_live_positions.json"

    def tearDown(self):
        self._tmp.cleanup()

    def _apply(self, ledger, wallet, side, size, n):
        lc = "ENTRY" if side == "BUY" else "EXIT"
        res = ledger.apply_copy_fill(_intent(wallet, side, size, n, lc),
                                     {"side": side, "size": size, "price": 100.0, "copy_fill_id": f"cf-{n}"})
        ledger.save()
        return res

    # Restart: a sleeve written before a restart is the same after a fresh load (durable ledger)
    def test_LEDGER_restart_keeps_sleeves(self):
        a = core.ManualLedger(path=self.path)
        self._apply(a, WA, "BUY", 1.0, 1)
        b = core.ManualLedger(path=self.path)
        self.assertAlmostEqual(b.wallet_coin_position(WA, "PNUT"), 1.0, places=9)
        self.assertAlmostEqual(b.coin_net("PNUT"), 1.0, places=9)

    # Two writers: a stale instance saving must not erase a sleeve another instance already saved
    def test_LEDGER_stale_writer_does_not_clobber_other_sleeve(self):
        a = core.ManualLedger(path=self.path)
        b = core.ManualLedger(path=self.path)  # loaded before a writes
        self._apply(a, WA, "BUY", 1.0, 1)
        self._apply(b, WB, "SELL", 2.0, 2)
        final = core.ManualLedger(path=self.path)
        self.assertAlmostEqual(final.wallet_coin_position(WA, "PNUT"), 1.0, places=9,
                               msg="A's sleeve was lost when stale B saved")
        self.assertAlmostEqual(final.wallet_coin_position(WB, "PNUT"), -2.0, places=9)

    # Ownership: an exit with no owned sleeve sends nothing (no ownership record -> send nothing)
    def test_OWN_exit_without_owned_sleeve_sends_nothing(self):
        from types import SimpleNamespace
        ledger = core.ManualLedger(path=self.path)
        cfg = core.ConfigManager(self._cfg_path())
        gw = core.SenderGateway(cfg, audit=mock.MagicMock(), ledger=ledger)
        exit_intent = _intent(WA, "SELL", 1.0, 9, "EXIT")
        exit_intent.decision = "EXIT_ALLOWED"
        exit_intent.wallet_position_before = 1.0
        exit_intent.coin_net_before = 1.0
        with mock.patch.object(core.SenderGateway, "_send_real", side_effect=AssertionError("must not send")) as sr, \
                mock.patch.object(core, "_follower_dex_names", return_value={""}):
            ok, reason = gw.send_if_allowed(exit_intent)
        self.assertFalse(ok)
        self.assertEqual(sr.call_count, 0)

    def _cfg_path(self):
        import json
        p = Path(self._tmp.name) / "live_config.json"
        p.write_text(json.dumps({"global_controls": {"send_mode": "ON"}, "wallets": {}}), encoding="utf-8")
        return p


if __name__ == "__main__":
    unittest.main(verbosity=2)
