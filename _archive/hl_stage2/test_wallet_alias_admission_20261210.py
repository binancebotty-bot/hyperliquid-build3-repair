#!/usr/bin/env python3
"""Wallet admission must not depend on a label. The address is the identity. A wallet with no sender_alias is admitted and
followed; the alias is only a display label, derived from the address when unset and kept unique. Two wallets sharing an
alias do not block admission either. Red-first. Run: python -m pytest -q test_wallet_alias_admission_20261210.py"""
import json, os, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = tempfile.mkdtemp(prefix="wallet_alias_")
os.environ.update({"HL_LIVE_AUDIT_DIR": TMP, "HL_LIVE_ENV_FILE": os.path.join(TMP, "missing.env"), "HL_LIVE_WS_ENABLED": "0"})
import _test_isolation  # noqa: E402,F401
import HL_Live_Copy_Service_Core as c  # noqa: E402

W1 = "0x" + "1a2b3c4d" + "0" * 32
W2 = "0x" + "9f8e7d6c" + "0" * 32


def cfg(wallets):
    p = Path(TMP) / f"cfg_{abs(hash(json.dumps(wallets, sort_keys=True)))}.json"
    p.write_text(json.dumps({"wallets": wallets, "global_controls": {}}), encoding="utf-8")
    return c.ConfigManager(p)


class WalletAliasAdmissionTest(unittest.TestCase):
    def test_wallet_without_alias_is_admitted_and_followed(self):
        m = cfg({W1: {"enabled": True, "mode": "ON", "copy_mode": "fixed", "fixed_notional": 12}})
        self.assertIn(W1, m.stream_wallets())  # admission is gone: the wallet is followed (ADM group removed wallet_admission)

    def test_shared_alias_does_not_block_admission(self):
        m = cfg({W1: {"enabled": True, "mode": "ON", "sender_alias": "desk"},
                 W2: {"enabled": True, "mode": "ON", "sender_alias": "desk"}})
        self.assertEqual(set(m.stream_wallets()), {W1, W2})  # both followed; a shared label never blocks

    def test_display_alias_is_derived_from_the_address_and_unique(self):
        m = cfg({W1: {"enabled": True, "mode": "ON", "sender_alias": "desk"},
                 W2: {"enabled": True, "mode": "ON", "sender_alias": "desk"}})
        a1, a2 = m.display_alias(W1), m.display_alias(W2)
        self.assertNotEqual(a1, a2, "two wallets must never share a display alias")
        self.assertTrue(a1 and a2)
        m2 = cfg({W1: {"enabled": True, "mode": "ON"}})
        self.assertEqual(m2.display_alias(W1), "1a2b3c4d", "unset alias: first 8 hex chars of the address")


if __name__ == "__main__":
    unittest.main()
