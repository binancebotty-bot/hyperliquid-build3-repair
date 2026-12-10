#!/usr/bin/env python3
"""G6 (Boss rule, checklist line 5 and 9): closes are never blocked. A close of our own sleeve whose coin net opposes the
exchange net (sign conflict) goes through, sized from the sleeve. Red-first. Run: python -m pytest -q test_gate_removal_g6_20261210.py"""
import os, sys, json, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = tempfile.mkdtemp(prefix="gate_g6_")
os.environ.update({"HL_LIVE_AUDIT_DIR": TMP, "HL_LIVE_ENV_FILE": os.path.join(TMP, "missing.env"), "HL_LIVE_WS_ENABLED": "0"})
import _test_isolation  # noqa: E402,F401
import HL_Live_Copy_Service_Core as c  # noqa: E402

WALLET = "0x" + "b" * 40
COIN = "ETH"


class CloseNeverBlockedBySignConflict(unittest.TestCase):
    def setUp(self):
        cfg = Path(TMP) / "live_config_g6.json"
        cfg.write_text(json.dumps({"wallets": {}, "global_controls": {}}), encoding="utf-8")
        c.LIVE_CONFIG_FILE = cfg
        snap = Path(TMP) / "snap_g6.json"
        # sleeve is +0.05 long; exchange shows -0.02 short (opposite sign)
        snap.write_text(json.dumps({"raw": {"assetPositions": [{"position": {"coin": COIN, "szi": "-0.02"}}]},
                                    "xyz_read_ok": True, "positions_by_coin": {}}), encoding="utf-8")
        c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE = snap

    def test_close_with_opposite_sign_exchange_net_is_not_blocked(self):
        fill = c.LeaderFill("fill-g6", WALLET, COIN, "SELL", 100.0, 0.05, c.utc_now_ms(), "TEST")
        it = c.Intent("intent-g6", fill, "SELL", 0.05, 5.0, "ON", "fixed", "ENTRY_ALLOWED", "",
                      f"sleeve:{WALLET}:{COIN}", "position-g6", "LONG", 0.05, 0.0, True, True,
                      c.utc_now_ms(), "lifecycle=EXIT")
        s = object.__new__(c.SenderGateway)
        s.cfg = SimpleNamespace(master_switch_now=lambda: True, send_mode_now=lambda: "ON")
        s.ledger = SimpleNamespace(coin_net=lambda k: 0.05)
        s._audit_proof_block_reason = lambda: ""
        s._manual_sleeves_for_coin = lambda coin: [(WALLET, {"signed_size": 0.05})]
        held = []
        s._hold_close_no_ownership = lambda intent, reason: held.append(reason)
        ok, res = s._pre_send_ownership_gate(it)
        self.assertTrue(ok, f"a close must not be blocked by a sign conflict: {res}")
        self.assertEqual(held, [])


if __name__ == "__main__":
    unittest.main()
