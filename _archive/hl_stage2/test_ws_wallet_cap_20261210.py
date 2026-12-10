#!/usr/bin/env python3
"""Boss rule (checklist line 11): at most 10 followed wallets on websockets; wallets beyond ten run on REST polling.
Single admission point: ConfigManager.stream_wallets(). Run: python -m pytest -q test_ws_wallet_cap_20261210.py"""
import os, sys, json, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = tempfile.mkdtemp(prefix="ws_cap_")
os.environ.update({"HL_LIVE_AUDIT_DIR": TMP, "HL_LIVE_ENV_FILE": os.path.join(TMP, "missing.env"), "HL_LIVE_WS_ENABLED": "0"})
import _test_isolation  # noqa: E402,F401
import HL_Live_Copy_Service_Core as c  # noqa: E402


def wallets(n):
    return {f"0x{i:040x}": {"enabled": True, "mode": "ON"} for i in range(1, n + 1)}


class WsWalletCapTest(unittest.TestCase):
    def cfg(self, n):
        p = Path(TMP) / f"cfg_{n}.json"
        p.write_text(json.dumps({"wallets": wallets(n), "global_controls": {}}), encoding="utf-8")
        return c.ConfigManager(p)

    def test_eleven_active_wallets_give_ten_websocket_slots(self):
        cfg = self.cfg(11)
        self.assertEqual(c.MAX_WALLETS, 10)
        self.assertEqual(len(cfg.stream_wallets()), 10)
        self.assertLessEqual(len(set(cfg.stream_wallets())), c.MAX_WALLETS)

    def test_the_eleventh_wallet_is_polled_not_dropped(self):
        cfg = self.cfg(11)
        ws = set(cfg.stream_wallets())
        active = set(cfg.active_wallets())
        self.assertEqual(len(active), 11)
        self.assertEqual(active - ws, set(cfg.wallets()) - ws, "every wallet outside the WS slots must be an active leader")
        self.assertEqual(len(active - ws), 1)


if __name__ == "__main__":
    unittest.main()
