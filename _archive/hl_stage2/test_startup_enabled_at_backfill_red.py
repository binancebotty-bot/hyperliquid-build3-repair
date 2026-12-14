"""RED: startup backfills enabled_at_ms from the enable timestamp a record already carries.

A wallet record that lacks enabled_at_ms but carries a legacy enable timestamp (``enabled_at``)
must get a durable enabled_at_ms at startup, and the backfill must be persisted to the config file.
A record that already has enabled_at_ms must never change.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as core  # noqa: E402

CARRIED_MS = 1_700_000_000_000
EXISTING_MS = 1_600_000_000_000


class StartupEnabledAtBackfill(unittest.TestCase):
    def test_missing_enabled_at_ms_is_backfilled_from_carried_timestamp_and_persisted(
        self,
    ):
        wallet_carried = "0x" + "a" * 40
        wallet_existing = "0x" + "b" * 40
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "live_config.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "wallets": {
                            wallet_carried: {
                                "enabled": True,
                                "mode": "ON",
                                "enabled_at": CARRIED_MS,
                            },
                            wallet_existing: {
                                "enabled": True,
                                "mode": "ON",
                                "enabled_at_ms": EXISTING_MS,
                            },
                        },
                        "global_controls": {},
                    }
                ),
                encoding="utf-8",
            )

            cfg = core.ConfigManager(cfg_path)

            # The carried enable timestamp is promoted to enabled_at_ms ...
            self.assertEqual(cfg.enabled_at_ms(wallet_carried), CARRIED_MS)
            # ... the record that already had one is untouched ...
            self.assertEqual(cfg.enabled_at_ms(wallet_existing), EXISTING_MS)
            # ... and the backfill is persisted.
            saved = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(
                saved["wallets"][wallet_carried]["enabled_at_ms"], CARRIED_MS
            )
            self.assertEqual(
                saved["wallets"][wallet_existing]["enabled_at_ms"], EXISTING_MS
            )
            # A restart reads the persisted value and does not move it.
            self.assertEqual(
                core.ConfigManager(cfg_path).enabled_at_ms(wallet_carried), CARRIED_MS
            )


if __name__ == "__main__":
    unittest.main()
