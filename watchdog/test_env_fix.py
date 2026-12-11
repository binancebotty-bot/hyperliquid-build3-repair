import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path

from engine_watchdog import check_close_retry
from run_watchdog import env_alerts, read_env_values, write_once

NOW = dt.datetime(2026, 12, 7, 9, 30, 0, tzinfo=dt.timezone.utc)
GOOD_ADDR = "0x" + "a" * 40
SECRET = "SECRET-VALUE-MUST-NOT-LEAK-12345"


class EnvFileChecks(unittest.TestCase):
    def test_reads_names_and_values_from_env_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".env.testnet"
            p.write_text(f"# comment\nHL_TESTNET_AGENT_PRIVATE_KEY={SECRET}\nHL_TESTNET_ACCOUNT_ADDRESS={GOOD_ADDR}\n", encoding="utf-8")
            values = read_env_values(p)
            self.assertEqual(values["HL_TESTNET_ACCOUNT_ADDRESS"], GOOD_ADDR)
            self.assertEqual(values["HL_TESTNET_AGENT_PRIVATE_KEY"], SECRET)

    def test_complete_env_gives_no_alerts(self):
        self.assertEqual(env_alerts({"HL_TESTNET_AGENT_PRIVATE_KEY": SECRET, "HL_TESTNET_ACCOUNT_ADDRESS": GOOD_ADDR}), [])

    def test_missing_name_is_alert_naming_it(self):
        msgs = env_alerts({"HL_TESTNET_ACCOUNT_ADDRESS": GOOD_ADDR})
        self.assertEqual(len(msgs), 1)
        self.assertIn("HL_TESTNET_AGENT_PRIVATE_KEY", msgs[0])

    def test_empty_value_is_alert(self):
        msgs = env_alerts({"HL_TESTNET_AGENT_PRIVATE_KEY": "", "HL_TESTNET_ACCOUNT_ADDRESS": GOOD_ADDR})
        self.assertEqual(len(msgs), 1)
        self.assertIn("HL_TESTNET_AGENT_PRIVATE_KEY", msgs[0])

    def test_bad_address_format_is_alert_and_value_not_printed(self):
        bad = "not-an-address-" + SECRET
        msgs = env_alerts({"HL_TESTNET_AGENT_PRIVATE_KEY": SECRET, "HL_TESTNET_ACCOUNT_ADDRESS": bad})
        self.assertEqual(len(msgs), 1)
        self.assertNotIn(SECRET, msgs[0])
        self.assertNotIn(bad, msgs[0])


class RunnerUsesEnvFile(unittest.TestCase):
    def test_runner_does_not_alert_env_when_env_file_is_complete(self):
        from engine_watchdog import build_status  # noqa: F401  (import check)
        with tempfile.TemporaryDirectory() as d:
            audit = Path(d) / "audit"
            audit.mkdir()
            env = Path(d) / ".env.testnet"
            env.write_text(f"HL_TESTNET_AGENT_PRIVATE_KEY={SECRET}\nHL_TESTNET_ACCOUNT_ADDRESS={GOOD_ADDR}\n", encoding="utf-8")
            (audit / "exchange_account_snapshot.json").write_text(
                json.dumps({"created_at": (NOW - dt.timedelta(seconds=10)).isoformat(), "spot_usdc_read_ok": True}), encoding="utf-8")
            (audit / "append_only").mkdir()
            (audit / "append_only" / "reconciliation.csv").write_text("terminal_state\nFILLED\n", encoding="utf-8")
            # The test process has none of the engine's names in its own environment; they must come from the env file.
            for n in ("HL_TESTNET_AGENT_PRIVATE_KEY", "HL_TESTNET_ACCOUNT_ADDRESS", "HL_USER_WALLET"):
                os.environ.pop(n, None)
            write_once(audit, NOW, env)
            status = json.loads((audit / "watchdog_status.json").read_text(encoding="utf-8"))
            self.assertEqual([a for a in status["alerts"] if "env" in a], [])
            self.assertNotIn(SECRET, json.dumps(status))


class CloseRetryWording(unittest.TestCase):
    def test_retry_alert_says_unconsumed_until_fix_b(self):
        rows = [{"terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED", "ts": (NOW - dt.timedelta(seconds=700)).isoformat()}]
        msgs = check_close_retry(rows, NOW)
        self.assertEqual(len(msgs), 1)
        self.assertIn("unconsumed close retries (fix B pending)", msgs[0])


if __name__ == "__main__":
    unittest.main()
