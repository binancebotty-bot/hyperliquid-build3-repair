"""Real poll→collapse→late-close→audit in a mock-transport/no-send cycle."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

W = "0x" + "a" * 40
NOW = 1_800_000_000_000


class LateClosedEnableSilence(unittest.TestCase):
    def check_cycle(self, cutoff, expected, merged):
        with tempfile.TemporaryDirectory(prefix="lane6-late-close-") as d:
            root = Path(d)
            with patch.dict(os.environ, dict(
                HL_LIVE_CATCHUP_COLLAPSE="1", HL_LIVE_CATCHUP_COLLAPSE_AGE_MS="600000",
                HL_LIVE_CATCHUP_NET_AGE_MS="60000", HL_LIVE_AUDIT_DIR=d,
                HL_LIVE_CONFIG_FILE=str(root / "cfg.json"), HL_LIVE_ENV_FILE=str(root / "missing.env"),
                HL_LIVE_PREWARM_SYMBOL_META="0", HL_LIVE_PREWARM_SDK_CLIENT="0",
                HL_LIVE_SCOPE_SWEEP_THREAD="0", HL_LIVE_DISABLE_NETWORK_REFRESH="1",
                HL_LIVE_HOT_SEND_WORKERS="1", HL_LIVE_WS_ENABLED="0",
            )):
                self.run_scenario(root, cutoff, expected, merged)

    def run_scenario(self, root, cutoff, expected, merged):
        # Import once, then give each cycle its own audit/data files rather than relying on import order.
        import HL_Live_Copy_Service_Core as c
        rows = [
            dict(tid=101, time=NOW - 720000, coin="BTC", side="B", px="100000", sz="1", startPosition="0"),
            dict(tid=102, time=NOW - 710000, coin="BTC", side="B", px="100000", sz="1", startPosition="1"),
            dict(tid=103, time=NOW - 30000, coin="BTC", side="A", px="100000", sz="2", startPosition="2"),
        ]
        a, b, close_id = [c.LeaderFillIngestor.execution_key(W, row) for row in rows]
        id_of = {"A": a, "B": b}
        cursor_start = NOW - 900000

        class Poll:
            def post(self, _url, *, json, timeout):
                if json.get("type") != "userFillsByTime":
                    raise AssertionError(f"unexpected transport: {json.get('type')}")
                return SimpleNamespace(json=lambda: [row for row in rows if json["startTime"] <= row["time"] <= json["endTime"]])

        def paths():
            result = {name: root / value.relative_to(c.AUDIT_DIR) for name, value in vars(c).items()
                      if name.isupper() and isinstance(value, Path) and value.is_relative_to(c.AUDIT_DIR)}
            result.update(AUDIT_DIR=root, LIVE_CONFIG_FILE=root / "cfg.json")
            return result

        with patch.multiple(c, **paths()),              patch.object(c, "utc_now_ms", return_value=NOW),              patch.object(c, "requests", Poll()),              patch.object(c.ExchangeReconciler, "fetch_snapshot", return_value=({}, "SNAPSHOT_SKIPPED")),              patch.object(c.SenderGateway, "_send_real", side_effect=AssertionError("physical send is forbidden")) as send,              patch.object(c, "collapse_stale_runs", wraps=c.collapse_stale_runs) as collapse,              patch.object(c, "already_closed_late_entries", wraps=c.already_closed_late_entries) as detect:
            c.atomic_write_json(c.LIVE_CONFIG_FILE, {
                "auto_send_enabled": False,
                "wallets": {W: {"enabled": True, "enabled_at_ms": cutoff, "mode": "ON",
                               "sender_alias": "fixture", "copy_mode": "fixed", "fixed_notional": 1000}},
            })
            c.atomic_write_json(c.CORE_RUNTIME_STATE_FILE, {"last_leader_poll_cursor_ms": {W: cursor_start}})
            core = c.LiveCopyCore(source_csv=root / "missing.csv")
            try:
                with patch.object(core, "_record_late_closed", wraps=core._record_late_closed) as record, \
                     patch.object(core.sender, "cancel_resting_entries_against",
                                  wraps=core.sender.cancel_resting_entries_against) as cancel:
                    summary = core.run_cycle(use_source_csv=False, poll_live=True, reconcile_exchange=False)
                    c._drain_status_write_workers()
                self.assertEqual(summary.poll_loop_status, "POLL_OK")
                self.assertTrue(collapse.called)
                self.assertTrue(detect.called)
                routed = [(call.args[0].leader_fill_id, (call.args[0].raw or {}).get("merged_fill_ids", []))
                          for call in record.call_args_list]
                self.assertEqual(routed, [(a, [b])] if merged else [(a, []), (b, [])])
                self.assertIn(a, core.dedupe.processed)
                self.assertIn(b, core.dedupe.processed)
                self.assertTrue({a, b} <= core.dedupe._confirmed_leader)
                if cutoff > rows[-1]["time"]:
                    self.assertIn(close_id, core.dedupe.processed)
                    cursor = c.read_leader_poll_cursors(c.load_json(c.CORE_RUNTIME_STATE_FILE, {})).get(W)
                    self.assertEqual(cursor, NOW)
                actual = [row for row in c.read_csv_rows(c.RECONCILIATION_CSV)
                          if row.get("leader_fill_id") in {a, b, close_id}]
                late = sorted(row["leader_fill_id"] for row in actual
                              if row.get("terminal_state") == "MISSED_ENTRY_LEADER_ALREADY_CLOSED")
                self.assertEqual(late, sorted(id_of[k] for k in expected))
                silent = {fid for fid, item in zip((a, b, close_id), rows) if item["time"] < cutoff}
                self.assertFalse([row for row in actual if row.get("leader_fill_id") in silent])
                for file in (c.ORDER_INTENTS_CSV, c.SEND_ATTEMPTS_CSV):
                    self.assertFalse([row for row in c.read_csv_rows(file) if row.get("leader_fill_id") in silent])
                self.assertFalse([call for call in cancel.call_args_list
                                  if call.args[0].leader_fill_id in {a, b} | silent])
                send.assert_not_called()
            finally:
                core._hot_stop_event.set()
                for worker in core._hot_threads:
                    worker.join(1)

    def test_all_pre_enable_after_real_collapse_is_silent(self):
        self.check_cycle(NOW - 10000, (), True)

    def test_mixed_boundary_keeps_only_eligible_late_row(self):
        self.check_cycle(NOW - 715000, ("B",), False)

    def test_post_enable_merged_group_keeps_both_late_rows(self):
        self.check_cycle(NOW - 800000, ("A", "B"), True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
