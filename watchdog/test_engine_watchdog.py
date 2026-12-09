import datetime as dt
import unittest

from engine_watchdog import apply_banner_health, banner_health_override, banner_state, build_status, check_all, check_close_retry, check_env_names, check_send_rows, check_snapshot

NOW = dt.datetime(2026, 12, 7, 9, 30, 0, tzinfo=dt.timezone.utc)
REQUIRED = {"HL_USER_WALLET", "HL_TESTNET_AGENT_PRIVATE_KEY", "HL_TESTNET_ACCOUNT_ADDRESS"}


def iso(seconds_ago):
    return (NOW - dt.timedelta(seconds=seconds_ago)).isoformat()


class SnapshotCheck(unittest.TestCase):
    def test_fresh_snapshot_is_green(self):
        self.assertIsNone(check_snapshot({"created_at": iso(30), "spot_usdc_read_ok": True}, NOW))

    def test_snapshot_older_than_two_minutes_is_red(self):
        msg = check_snapshot({"created_at": iso(121), "spot_usdc_read_ok": True}, NOW)
        self.assertIsNotNone(msg)
        self.assertIn("snapshot", msg.lower())

    def test_snapshot_one_second_in_future_is_red(self):
        created = (NOW + dt.timedelta(seconds=1)).isoformat()
        self.assertIsNotNone(check_snapshot({"created_at": created, "spot_usdc_read_ok": True}, NOW))

    def test_spot_read_not_ok_is_red(self):
        self.assertIsNotNone(check_snapshot({"created_at": iso(5), "spot_usdc_read_ok": False}, NOW))


class SendRowCheck(unittest.TestCase):
    def test_real_terminal_state_is_green(self):
        self.assertEqual(check_send_rows([{"terminal_state": "FILLED"}]), [])

    def test_sdk_unavailable_is_red(self):
        self.assertEqual(len(check_send_rows([{"terminal_state": "SDK_UNAVAILABLE"}])), 1)

    def test_sender_not_configured_is_red(self):
        self.assertEqual(len(check_send_rows([{"terminal_state": "SENDER_NOT_CONFIGURED"}])), 1)

    def test_fault_identity_survives_reconciliation_rotation(self):
        failed = {"terminal_state": "SDK_UNAVAILABLE", "ts": "2026-12-07T09:00:00+00:00"}
        before_rotation = check_send_rows([failed])[0]
        after_rotation = check_send_rows([{"terminal_state": "FILLED"}, failed])[0]
        self.assertEqual(before_rotation, after_rotation)


class CloseRetryCheck(unittest.TestCase):
    def test_fault_identity_survives_reconciliation_rotation(self):
        failed = {"terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED", "ts": iso(7200)}
        before_rotation = check_close_retry([failed], NOW)[0]
        after_rotation = check_close_retry([{"terminal_state": "FILLED"}, failed], NOW)[0]
        self.assertEqual(before_rotation, after_rotation)

    def test_recent_retry_row_is_green(self):
        rows = [{"terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED", "ts": iso(300)}]
        self.assertEqual(check_close_retry(rows, NOW), [])

    def test_created_at_retry_row_older_than_ten_minutes_is_red(self):
        rows = [{"terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED", "created_at": iso(7200)}]
        alerts = check_close_retry(rows, NOW)
        self.assertEqual(len(alerts), 1)
        self.assertIn("older than 10 minutes", alerts[0])
        self.assertNotIn("missing or unparseable ts", alerts[0])

    def test_recent_created_at_retry_row_is_green(self):
        rows = [{"terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED", "created_at": iso(60)}]
        self.assertEqual(check_close_retry(rows, NOW), [])

    def test_retry_row_ts_future_by_five_seconds_is_red(self):
        future = (NOW + dt.timedelta(seconds=6)).isoformat()
        alerts = check_close_retry([{"terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED", "ts": future}], NOW)
        self.assertEqual(len(alerts), 1)
        self.assertIn("in the future", alerts[0])

    def test_created_at_retry_row_future_by_five_seconds_is_red(self):
        future = (NOW + dt.timedelta(seconds=6)).isoformat()
        alerts = check_close_retry([{"terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED", "created_at": future}], NOW)
        self.assertEqual(len(alerts), 1)
        self.assertIn("in the future", alerts[0])

    def test_retry_row_without_timestamp_is_unparseable(self):
        rows = [{"terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED"}]
        alerts = check_close_retry(rows, NOW)
        self.assertEqual(len(alerts), 1)
        self.assertIn("close retry row has missing or unparseable ts", alerts[0])
        self.assertIn("row-", alerts[0])

    def test_retry_row_older_than_ten_minutes_is_red(self):
        rows = [{"terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED", "ts": iso(601)}]
        alerts = check_close_retry(rows, NOW)
        self.assertEqual(len(alerts), 1)
        self.assertIn("older than 10 minutes", alerts[0])

    def test_retry_row_with_consumer_is_green(self):
        rows = [
            {"terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED", "intent_id": "retry-1", "ts": iso(601)},
            {"action": "CLOSE_RETRY_CONSUMED", "terminal_state": "CLOSE_RETRY_CONSUMED",
             "intent_id": "retry-1", "notes": "consumes_intent_id=retry-1; later close filled and current position is flat"},
        ]
        self.assertEqual(check_close_retry(rows, NOW), [])

    def test_retry_row_without_consumer_remains_red(self):
        rows = [{"terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED", "intent_id": "retry-1", "ts": iso(601)}]
        alerts = check_close_retry(rows, NOW)
        self.assertEqual(len(alerts), 1)
        self.assertIn("older than 10 minutes", alerts[0])


class EnvCheck(unittest.TestCase):
    def test_all_names_present_is_green(self):
        self.assertEqual(check_env_names(REQUIRED, REQUIRED), [])

    def test_missing_name_is_red_and_reports_name_only(self):
        msgs = check_env_names(REQUIRED - {"HL_USER_WALLET"}, REQUIRED)
        self.assertEqual(len(msgs), 1)
        self.assertIn("HL_USER_WALLET", msgs[0])


class CheckAll(unittest.TestCase):
    def test_healthy_inputs_produce_no_alerts(self):
        out = check_all(
            snapshot={"created_at": iso(10), "spot_usdc_read_ok": True},
            send_rows=[{"terminal_state": "FILLED"}],
            close_retry_rows=[],
            env_names=REQUIRED,
            required_env=REQUIRED,
            now=NOW,
        )
        self.assertEqual(out, [])

    def test_any_failing_condition_turns_banner_red(self):
        out = check_all(
            snapshot={"created_at": iso(10), "spot_usdc_read_ok": True},
            send_rows=[{"terminal_state": "SDK_UNAVAILABLE"}],
            close_retry_rows=[],
            env_names=REQUIRED,
            required_env=REQUIRED,
            now=NOW,
        )
        self.assertTrue(out)

    def test_missing_env_name_is_wired_into_check_all(self):
        out = check_all(
            snapshot={"created_at": iso(10), "spot_usdc_read_ok": True},
            send_rows=[],
            close_retry_rows=[],
            env_names=REQUIRED - {"HL_USER_WALLET"},
            required_env=REQUIRED,
            now=NOW,
        )
        self.assertTrue(any("HL_USER_WALLET" in alert for alert in out))


class Robustness(unittest.TestCase):
    def test_snapshot_missing_created_at_is_red_not_crash(self):
        self.assertIsNotNone(check_snapshot({"spot_usdc_read_ok": True}, NOW))

    def test_snapshot_naive_timestamp_is_red_not_crash(self):
        naive = (NOW - dt.timedelta(seconds=5)).replace(tzinfo=None).isoformat()
        self.assertIsNotNone(check_snapshot({"created_at": naive, "spot_usdc_read_ok": True}, NOW))

    def test_send_row_missing_terminal_state_is_red_not_crash(self):
        self.assertEqual(len(check_send_rows([{"intent_id": "x"}])), 1)

    def test_close_retry_naive_timestamp_is_red_not_crash(self):
        naive = (NOW - dt.timedelta(seconds=700)).replace(tzinfo=None).isoformat()
        rows = [{"terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED", "ts": naive}]
        self.assertEqual(len(check_close_retry(rows, NOW)), 1)

    def test_snapshot_exactly_120_seconds_is_green(self):
        self.assertIsNone(check_snapshot({"created_at": iso(120), "spot_usdc_read_ok": True}, NOW))


class WatchdogStatusFile(unittest.TestCase):
    def test_no_alerts_writes_green_status(self):
        status = build_status([], NOW)
        self.assertEqual(status["state"], "GREEN")
        self.assertEqual(status["alerts"], [])

    def test_alerts_write_red_status(self):
        status = build_status(["exchange snapshot older than 2 minutes"], NOW)
        self.assertEqual(status["state"], "RED")

    def test_banner_green_for_fresh_green_status(self):
        self.assertEqual(banner_state(build_status([], NOW), NOW), "GREEN")

    def test_banner_red_for_red_status(self):
        self.assertEqual(banner_state(build_status(["x"], NOW), NOW), "RED")

    def test_banner_red_when_watchdog_file_missing(self):
        self.assertEqual(banner_state(None, NOW), "RED")

    def test_banner_red_when_status_stale(self):
        stale = build_status([], NOW - dt.timedelta(seconds=121))
        self.assertEqual(banner_state(stale, NOW), "RED")

    def test_banner_green_at_120_seconds_and_red_at_121(self):
        self.assertEqual(banner_state(build_status([], NOW - dt.timedelta(seconds=120)), NOW), "GREEN")
        self.assertEqual(banner_state(build_status([], NOW - dt.timedelta(seconds=121)), NOW), "RED")

    def test_banner_red_for_non_list_alerts(self):
        status = {"state": "GREEN", "written_at": NOW.isoformat(), "alerts": "oops"}
        self.assertEqual(banner_state(status, NOW), "RED")

    def test_one_second_future_written_at_is_red(self):
        self.assertEqual(banner_state(build_status([], NOW + dt.timedelta(seconds=1)), NOW), "RED")

    def test_banner_red_when_status_malformed(self):
        self.assertEqual(banner_state({"state": "GREEN"}, NOW), "RED")
        self.assertEqual(banner_state({"state": "GREEN", "written_at": "not-a-time"}, NOW), "RED")


class FailOpenRegressions(unittest.TestCase):
    def test_future_written_at_is_red(self):
        future = build_status([], NOW + dt.timedelta(seconds=60))
        self.assertEqual(banner_state(future, NOW), "RED")

    def test_build_status_non_list_alerts_is_red(self):
        self.assertEqual(build_status(None, NOW)["state"], "RED")
        self.assertEqual(build_status("oops", NOW)["state"], "RED")

    def test_banner_state_naive_now_is_red_not_crash(self):
        naive_now = NOW.replace(tzinfo=None)
        self.assertEqual(banner_state(build_status([], NOW), naive_now), "RED")


class ApplyBannerHealth(unittest.TestCase):
    def test_red_status_sets_red_health_on_banner(self):
        banner = {"account_value": 1.0}
        apply_banner_health(banner, build_status(["snapshot stale"], NOW), NOW)
        self.assertEqual(banner["health"]["level"], "red")

    def test_green_status_leaves_banner_health_alone(self):
        banner = {"account_value": 1.0}
        apply_banner_health(banner, build_status([], NOW), NOW)
        self.assertNotIn("health", banner)

    def test_missing_status_sets_red_health(self):
        banner = {}
        apply_banner_health(banner, None, NOW)
        self.assertEqual(banner["health"]["level"], "red")


class RunnerWritesStatus(unittest.TestCase):
    def test_write_once_writes_red_status_for_stale_snapshot(self):
        import json
        import tempfile
        from pathlib import Path

        from run_watchdog import write_once

        with tempfile.TemporaryDirectory() as d:
            audit = Path(d)
            (audit / "exchange_account_snapshot.json").write_text(
                json.dumps({"created_at": iso(600), "spot_usdc_read_ok": True}), encoding="utf-8")
            (audit / "reconciliation.csv").write_text("terminal_state\n", encoding="utf-8")
            write_once(audit, NOW)
            status = json.loads((audit / "watchdog_status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["state"], "RED")

    def test_write_once_missing_environment_names_is_red(self):
        import json
        import os
        import tempfile
        from pathlib import Path

        from run_watchdog import REQUIRED_ENV, write_once

        with tempfile.TemporaryDirectory() as d:
            audit = Path(d)
            (audit / "exchange_account_snapshot.json").write_text(
                json.dumps({"created_at": iso(10), "spot_usdc_read_ok": True}), encoding="utf-8")
            (audit / "append_only").mkdir()
            (audit / "append_only" / "reconciliation.csv").write_text("terminal_state\\n", encoding="utf-8")
            saved = {name: os.environ.pop(name, None) for name in REQUIRED_ENV}
            try:
                write_once(audit, NOW)
            finally:
                for name in REQUIRED_ENV:
                    if saved[name] is not None:
                        os.environ[name] = saved[name]
            status = json.loads((audit / "watchdog_status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["state"], "RED")


class BannerHealthOverride(unittest.TestCase):
    def test_green_status_gives_no_override(self):
        self.assertIsNone(banner_health_override(build_status([], NOW), NOW))

    def test_red_status_gives_red_health_with_first_alert(self):
        out = banner_health_override(build_status(["exchange snapshot older than 2 minutes"], NOW), NOW)
        self.assertEqual(out["level"], "red")
        self.assertIn("exchange snapshot older than 2 minutes", out["text"])

    def test_missing_status_gives_red_health(self):
        self.assertEqual(banner_health_override(None, NOW)["level"], "red")

    def test_stale_status_gives_red_health(self):
        stale = build_status([], NOW - dt.timedelta(seconds=121))
        self.assertEqual(banner_health_override(stale, NOW)["level"], "red")


if __name__ == "__main__":
    unittest.main()
