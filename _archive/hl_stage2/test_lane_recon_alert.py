"""Reconciliation rows carry price context for tolerance decisions and resting limits."""
import csv
import os
import tempfile
from pathlib import Path

os.environ.setdefault('HL_LIVE_ENV_FILE', str(Path(tempfile.gettempdir()) / 'lane-recon-alert-no-env'))
os.environ.setdefault('HL_LIVE_LIQ_PARITY', '0')
os.environ.setdefault('HL_LIVE_SCOPE_SWEEP_THREAD', '0')

import HL_Live_Copy_Service_Core as c


def test_recon_alert_rows_include_price_context():
    with tempfile.TemporaryDirectory(prefix='lane_recon_alert_') as temp:
        c.RECONCILIATION_CSV = Path(temp) / 'reconciliation.csv'
        audit = c.AuditLogWriter()
        context = {
            'leader_wallet': '0x' + 'd' * 40,
            'coin': 'BTC',
            'price': 103.0,
            'leader_price': 100.0,
            'tolerance': 20.0,
        }
        audit.append_reconciliation('MISSED_ENTRY_DECISION', 'OUT_OF_TOLERANCE', **context)
        gateway = object.__new__(c.SenderGateway)
        gateway.audit = audit
        gateway._parse_hl_response = lambda response: (True, 'ORDER_RESTING', 'oid-1', '')
        gateway._register_resting_entry = lambda *args: None
        intent = type('IntentFixture', (), {
            'fill': type('FillFixture', (), {
                'leader_wallet': context['leader_wallet'], 'leader_fill_id': 'fill-1',
                'coin': context['coin'], 'price': context['leader_price'],
            })(),
            'intent_id': 'intent-1', 'copy_size': 1.0, 'copy_side': 'BUY',
        })()
        missed = {'leader_px': context['leader_price'], 'market_px': context['price'],
                  'tolerance_bps': context['tolerance'], 'adverse_bps': 300.0}
        gateway._resting_entry_result(intent, 'BTC', {}, 100.0, 1.0, {}, missed, 'price moved')
        with c.RECONCILIATION_CSV.open(encoding='utf-8', newline='') as handle:
            rows = list(csv.DictReader(handle))
        assert len(rows) == 2, rows
        assert [(row['event'], row['status']) for row in rows] == [
            ('MISSED_ENTRY_DECISION', 'OUT_OF_TOLERANCE'),
            ('RESTING_LIMIT_PLACED', 'ORDER_RESTING'),
        ]
        decision, placement = rows
        for row in rows:
            assert row['leader_wallet'] == context['leader_wallet'], row
            assert row['coin'] == 'BTC', row
            assert float(row['leader_price']) == 100.0, row
            assert float(row['tolerance']) == 20.0, row
        assert float(decision['price']) == 103.0, decision
        assert float(placement['price']) == 100.0, placement
        assert placement['exchange_order_id'] == 'oid-1', placement


def main():
    test_recon_alert_rows_include_price_context()
    print('RESULT::LANE_RECON_ALERT_CONTEXT_PASS')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'RESULT::LANE_RECON_ALERT_CONTEXT_FAIL | {type(exc).__name__}: {exc}')
        raise
