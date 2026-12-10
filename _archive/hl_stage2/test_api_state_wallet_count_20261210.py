#!/usr/bin/env python3
"""/api/state must report the real copying count from the live config (not the retired wallet_gate.json, which reads 0).
Ten enabled, non-OFF wallets in live_config.json -> wallet_gate_on_count == 10. Red-first.
Run: python -m pytest -q test_api_state_wallet_count_20261210.py"""
import json, os, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = tempfile.mkdtemp(prefix="api_state_count_")
os.environ.update({"HL_LIVE_AUDIT_DIR": TMP, "HL_LIVE_ENV_FILE": os.path.join(TMP, "missing.env"), "HL_LIVE_WS_ENABLED": "0",
                   "HL_FOLLOWER_NETWORK": "testnet", "HL_LEADER_NETWORK": "mainnet"})
import _test_isolation  # noqa: E402,F401
import HL_Copy_App_SSOT as u  # noqa: E402


class ApiStateWalletCount(unittest.TestCase):
    def test_ten_live_wallets_are_reported(self):
        cfg = Path(TMP) / "live_config.json"
        wallets = {f"0x{i:040x}": {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 12} for i in range(1, 11)}
        cfg.write_text(json.dumps({"wallets": wallets, "global_controls": {}}), encoding="utf-8")
        u.LIVE_COPY_CONFIG_FILE = cfg
        body = json.loads(u.api_state().body)
        self.assertEqual(body["wallet_gate_on_count"], 10)
        self.assertEqual(len(body["wallet_gate_on"]), 10)


if __name__ == "__main__":
    unittest.main()
