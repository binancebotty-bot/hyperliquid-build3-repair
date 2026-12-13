"""ITEM 5 RED test: a wallet record missing enabled_at_ms is backfilled at startup.

The engine starts and must not treat every historical fill of an enabled wallet as pre-enable
history (silent, cursor only) just because enabled_at_ms was never written. Startup uses the earliest
audit evidence for the wallet, else the engine start time, persists it, and never rewrites an
existing value.

    python test_startup_enable_backfill_20261211.py
"""

import csv
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="enablebackfill_"))
CONFIG = TMP / "live_config.json"
AUDIT = TMP / "append_only"
os.environ.update(
    {
        "HL_LIVE_AUDIT_DIR": str(TMP),
        "HL_LIVE_CONFIG_FILE": str(CONFIG),
        "HL_LIVE_SOURCE_FILLS": str(TMP / "none.csv"),
        "HL_LIVE_ENV_FILE": str(TMP / "none.env"),
        "HL_LIVE_WS_ENABLED": "0",
        "HL_LIVE_SCOPE_SWEEP_THREAD": "0",
        "HL_LIVE_PREWARM_SYMBOL_META": "0",
        "HL_LIVE_PREWARM_SDK_CLIENT": "0",
        "HL_LIVE_MOCK_SEND": "1",
    }
)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as core_mod  # noqa: E402

EVIDENCED = "0x" + "b" * 40
NO_EVIDENCE = "0x" + "d" * 40
PRESENT = "0x" + "c" * 40
EARLIEST_MS = 1_700_000_000_000


def seed_audit_evidence():
    AUDIT.mkdir(parents=True, exist_ok=True)
    path = AUDIT / "reconciliation.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(
            fh, fieldnames=["created_at_ms", "event", "leader_wallet", "leader_fill_id"]
        )
        w.writeheader()
        w.writerow(
            {
                "created_at_ms": EARLIEST_MS,
                "event": "ALERT",
                "leader_wallet": EVIDENCED,
                "leader_fill_id": "historical-fill-1",
            }
        )


class StartupEnableBackfill(unittest.TestCase):
    def test_missing_enabled_at_ms_backfilled_at_startup(self):
        CONFIG.write_text(
            json.dumps(
                {
                    "global_controls": {"send_mode": "OFF"},
                    "wallets": {
                        EVIDENCED: {
                            "enabled": True,
                            "mode": "LIVE",
                            "fixed_notional": 10,
                        },
                        NO_EVIDENCE: {
                            "enabled": True,
                            "mode": "LIVE",
                            "fixed_notional": 10,
                        },
                        PRESENT: {
                            "enabled": True,
                            "enabled_at_ms": 123,
                            "mode": "LIVE",
                            "fixed_notional": 10,
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        seed_audit_evidence()
        core_mod.LiveCopyCore(source_csv=TMP / "none.csv")
        saved = json.loads(CONFIG.read_text(encoding="utf-8"))
        self.assertEqual(
            EARLIEST_MS,
            int(saved["wallets"][EVIDENCED].get("enabled_at_ms") or 0),
            "the earliest audit evidence must win when it exists",
        )
        self.assertEqual(
            int(core_mod.PROCESS_STARTED_AT_MS),
            int(saved["wallets"][NO_EVIDENCE].get("enabled_at_ms") or 0),
            "a wallet with no audit evidence falls back to the engine start time",
        )
        self.assertEqual(
            123,
            int(saved["wallets"][PRESENT].get("enabled_at_ms")),
            "an existing enabled_at_ms must never be rewritten",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
