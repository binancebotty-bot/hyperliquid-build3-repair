import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(os.environ.get('REPLAY_FIX_ROOT', Path(__file__).resolve().parents[2]))
MODULE_DIR = ROOT / '_archive' / 'hl_stage2'
sys.path.insert(0, str(MODULE_DIR))
import HL_Live_Copy_Service_Core as engine


class SequencedIngestor:
    def __init__(self, batches):
        self.batches = list(batches)
        self.calls = []

    def poll_hyperliquid_fills(self, wallet, start_ms, end_ms):
        self.calls.append((wallet, start_ms, end_ms))
        return self.batches[len(self.calls) - 1]


class PartialResumeMultiCycleTest(unittest.TestCase):
    def configure_temp_paths(self, tmp):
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

    def make_core(self, wallet, ingestor, cursor=None):
        core = engine.LiveCopyCore(source_csv=engine.RAW_LEADER_FILLS_CSV)
        core.ingestor = ingestor
        core.ws.ingestor = ingestor
        core._leader_poll_due = lambda: True
        core.poll_wallets = lambda: [wallet]
        if cursor is not None:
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
        return core

    def make_fill(self, fill_id, wallet, timestamp_ms):
        return engine.LeaderFill(fill_id, wallet, 'TON', 'BUY', 2.0, 10.0,
                                 timestamp_ms, 'POLL', raw={'dir': 'Open Long'})

    def test_partial_poll_resumes_durably_at_last_fill_and_ok_advances_to_now(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            tmp = Path(td)
            self.configure_temp_paths(tmp)
            wallet = '0x' + 'b' * 40
            engine.atomic_write_json(engine.LIVE_CONFIG_FILE, {
                'auto_send_enabled': False,
                'wallets': {wallet: {'enabled': True, 'mode': 'ON', 'copy_mode': 'fixed', 'fixed_notional': 10}},
                'global_controls': {'min_notional': 10},
            })
            now = engine.utc_now_ms()
            cursor = now - 10 * 86400000
            engine.atomic_write_json(engine.CORE_RUNTIME_STATE_FILE, {
                'live_start_ms': 1,
                'last_leader_poll_cursor_ms': {wallet: cursor},
            })
            t1, t2, t3 = now - 9 * 86400000, now - 8 * 86400000, now - 7 * 86400000
            fills1 = [self.make_fill('partial-T1', wallet, t1), self.make_fill('partial-T2', wallet, t2)]
            fill3 = self.make_fill('partial-T3', wallet, t3)
            recorder = SequencedIngestor([(fills1, 'POLL_PARTIAL'), ([fill3], 'POLL_OK')])
            first = self.make_core(wallet, recorder, cursor)

            first.run_cycle(use_source_csv=False, poll_live=True, poll_copy=False)
            expected_call1 = cursor - engine.LEADER_POLL_OVERLAP_MS
            self.assertEqual(recorder.calls[0][1], expected_call1,
                             f'call 1 start {recorder.calls[0][1]} != cursor-overlap {expected_call1}')
            state1 = engine.load_json(engine.CORE_RUNTIME_STATE_FILE, {})
            durable_cursor = state1['last_leader_poll_cursor_ms'][wallet.lower()]
            expected_durable = t2 + engine.LEADER_POLL_OVERLAP_MS
            self.assertEqual(durable_cursor, expected_durable,
                             f'durable partial cursor {durable_cursor} != T2+overlap {expected_durable}')
            # the read subtracts the overlap, so the next request starts exactly at T2
            expected_call2 = t2

            second = self.make_core(wallet, recorder)
            second._leader_poll_cursors = {wallet: durable_cursor}
            second._held_read_cursor = {wallet: durable_cursor}
            second.run_cycle(use_source_csv=False, poll_live=True, poll_copy=False)
            actual_call2 = recorder.calls[1][1]
            print('OBSERVED call1_start', recorder.calls[0][1], 'expected', expected_call1, flush=True)
            print('OBSERVED durable_partial_cursor', durable_cursor, 'expected', expected_durable, flush=True)
            print('OBSERVED call2_start', actual_call2, 'expected', expected_call2, flush=True)
            intents = engine.read_csv_rows(engine.ORDER_INTENTS_CSV)
            recon = engine.read_csv_rows(engine.RECONCILIATION_CSV)
            intent_ids = {row.get('leader_fill_id') for row in intents}
            recon_ids = {row.get('leader_fill_id') for row in recon}
            # "every leader fill ends in a row": either its own order intent, or a merged-fill
            # ledger row (consecutive same-coin fills ride on one order - see FILL_MERGED).
            for fill_id in ('partial-T1', 'partial-T2', 'partial-T3'):
                self.assertTrue(fill_id in intent_ids or fill_id in recon_ids,
                                f'{fill_id} ended in no row at all; intents={intent_ids} recon={recon_ids}')
            self.assertIn('partial-T1', intent_ids, f'T1 should head the order; intents={intent_ids}')
            self.assertIn('partial-T3', intent_ids, f'T3 should have its own order; intents={intent_ids}')
            state2 = engine.load_json(engine.CORE_RUNTIME_STATE_FILE, {})
            ok_cursor = state2['last_leader_poll_cursor_ms'][wallet.lower()]
            print('OBSERVED distinct_intent_ids', sorted(intent_ids.intersection({'partial-T1', 'partial-T2', 'partial-T3'})), flush=True)
            print('OBSERVED poll_ok_cursor', ok_cursor, 'now_end_ms', recorder.calls[1][2], flush=True)
            self.assertEqual(actual_call2, expected_call2,
                             f'call 2 start {actual_call2} != T2+overlap {expected_call2}')
            self.assertGreaterEqual(ok_cursor, recorder.calls[1][2] - engine.LEADER_POLL_OVERLAP_MS,
                                    f'POLL_OK cursor {ok_cursor} did not advance to ~now {recorder.calls[1][2]}')
            self.assertLess(abs(ok_cursor - recorder.calls[1][2]), 5000,
                            f'POLL_OK cursor {ok_cursor} not near now {recorder.calls[1][2]}')

            print('PASS call1_start', recorder.calls[0][1], 'expected', expected_call1)
            print('PASS durable_partial_cursor', durable_cursor, 'expected', expected_call2)
            print('PASS call2_start', recorder.calls[1][1], 'expected', expected_call2)
            print('PASS distinct_intent_ids', sorted(intent_ids.intersection({'partial-T1', 'partial-T2', 'partial-T3'})))
            print('PASS poll_ok_cursor', ok_cursor, 'now_end_ms', recorder.calls[1][2])


if __name__ == '__main__':
    unittest.main(verbosity=2)
