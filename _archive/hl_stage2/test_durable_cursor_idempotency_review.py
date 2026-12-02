import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(os.environ.get('REPLAY_FIX_ROOT', Path(__file__).resolve().parent))
MODULE_DIR = ROOT / '_archive' / 'hl_stage2'
sys.path.insert(0, str(MODULE_DIR))
import HL_Live_Copy_Service_Core as engine


class RecordingIngestor:
    def __init__(self, fill):
        self.fill = fill
        self.calls = []

    def poll_hyperliquid_fills(self, wallet, start_ms, end_ms):
        self.calls.append((wallet, start_ms, end_ms))
        return [self.fill], 'POLL_OK'


class DurableCursorReplayTest(unittest.TestCase):
    def test_same_fill_twice_has_exactly_one_intent(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            tmp = Path(td)
            engine.BASE_DIR = tmp
            engine.ENGINE_OUTPUT_DIR = tmp / 'out'
            engine.AUDIT_DIR = tmp / 'audit'
            engine.APPEND_ONLY_DIR = engine.AUDIT_DIR / 'append_only'
            engine.LIVE_CONFIG_FILE = engine.AUDIT_DIR / 'live_config.json'
            engine.SERVICE_STATE_FILE = engine.AUDIT_DIR / 'live_service_state.json'
            engine.CORE_RUNTIME_STATE_FILE = engine.AUDIT_DIR / 'clean_core_runtime_state.json'
            engine.COPY_POLL_STATE_FILE = engine.AUDIT_DIR / 'copy_poll_state.json'
            engine.LIVE_WS_HEALTH_FILE = engine.AUDIT_DIR / 'live_ws_health.json'
            engine.MANUAL_LIVE_POSITIONS_FILE = engine.AUDIT_DIR / 'manual_live_positions.json'
            engine.EXCHANGE_ACCOUNT_SNAPSHOT_FILE = engine.AUDIT_DIR / 'exchange_account_snapshot.json'
            engine.RESTING_ENTRY_ORDERS_FILE = engine.AUDIT_DIR / 'resting_entry_orders.json'
            engine.STANDING_CLOSES_FILE = engine.AUDIT_DIR / 'standing_recovery_closes.json'
            engine.LIVE_INTEGRITY_STATUS_FILE = engine.AUDIT_DIR / 'live_integrity_status.json'
            engine.ORDER_INTENTS_CSV = engine.APPEND_ONLY_DIR / 'order_intents.csv'
            engine.SEND_ATTEMPTS_CSV = engine.APPEND_ONLY_DIR / 'send_attempts.csv'
            engine.LIVE_FILLS_CSV = engine.APPEND_ONLY_DIR / 'live_fills.csv'
            engine.RECONCILIATION_CSV = engine.APPEND_ONLY_DIR / 'reconciliation.csv'
            engine.ERRORS_CSV = engine.APPEND_ONLY_DIR / 'errors.csv'
            engine.RAW_LEADER_FILLS_CSV = engine.ENGINE_OUTPUT_DIR / 'raw_live_fills.csv'
            engine.MANUAL_WALLETS_FILE = tmp / 'manual_wallets.txt'
            engine.WALLET_GATE_FILE = tmp / 'wallet_gate.json'
            engine.UI_STATE_FILE = tmp / 'ui_state.json'
            engine.FORBIDDEN_LIVE_POSITIONS_FILE = engine.AUDIT_DIR / 'live_positions.json'
            engine.FORBIDDEN_WOULD_SEND_ORDERS_CSV = engine.APPEND_ONLY_DIR / 'would_send_orders.csv'
            engine.ensure_dirs()
            wallet = '0x' + 'a' * 40
            engine.atomic_write_json(engine.LIVE_CONFIG_FILE, {'auto_send_enabled': False, 'wallets': {wallet: {'enabled': True, 'mode': 'ON', 'copy_mode': 'fixed', 'fixed_notional': 10}}, 'global_controls': {'min_notional': 10}})
            now = engine.utc_now_ms()
            cursor = now - 10 * 86400000
            fill = engine.LeaderFill('durable-replay-fill', wallet, 'TON', 'BUY', 2.0, 10.0, now - 9 * 86400000, 'POLL', raw={'dir': 'Open Long'})
            engine.atomic_write_json(engine.CORE_RUNTIME_STATE_FILE, {'live_start_ms': 1, 'last_leader_poll_cursor_ms': {wallet: cursor}})
            core = engine.LiveCopyCore(source_csv=engine.RAW_LEADER_FILLS_CSV)
            recorder = RecordingIngestor(fill)
            core.ingestor = recorder
            core.ws.ingestor = recorder
            core._leader_poll_due = lambda: True
            core.poll_wallets = lambda: [wallet]
            core._held_read_cursor = {wallet: cursor}
            core.sender.refresh_asset_universe = lambda: None
            core.ws.write_health = lambda: {}
            core.sender.prune_standing_closes = lambda: None
            core.sender.escalate_stale_closes = lambda: None
            core.sender.guard_standing_closes = lambda: None
            core.sender.kick_watched_books = lambda: None
            core.sender.resting_entries = lambda: False
            core._daily_loss_block = lambda: ''
            core._scope_sweep_block = lambda: ''
            summary = core.run_cycle(use_source_csv=False, poll_live=True, poll_copy=False)
            core._leader_poll_due = lambda: True
            summary = core.run_cycle(use_source_csv=False, poll_live=True, poll_copy=False)
            expected = cursor - engine.LEADER_POLL_OVERLAP_MS
            self.assertEqual(recorder.calls[0][1], expected)
            self.assertGreaterEqual(summary.leader_fills_seen, 1)
            rows = engine.read_csv_rows(engine.ORDER_INTENTS_CSV)
            self.assertEqual(sum(r.get('leader_fill_id') == fill.leader_fill_id for r in rows), 1, rows)


if __name__ == '__main__':
    unittest.main()
