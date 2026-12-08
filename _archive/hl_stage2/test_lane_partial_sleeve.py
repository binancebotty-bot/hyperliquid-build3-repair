"""Partial resting fills remain exactly attributed to their leader sleeve."""
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
_TMP = Path(tempfile.mkdtemp(prefix='partial_sleeve_'))
os.environ['HL_LIVE_ENV_FILE'] = str(_TMP / 'no-env-file')
os.environ['HL_ENABLE_LIVE_SEND'] = '0'
import HL_Live_Copy_Service_Core as c


def test_partial_resting_fills_preserve_exact_per_leader_sleeve():
    ledger = c.ManualLedger(path=_TMP / 'ledger.json')
    gateway = c.SenderGateway.__new__(c.SenderGateway)
    gateway.ledger = ledger
    gateway.owed = c.OwedCloseQueue(path=_TMP / 'owed.json')
    order = {'oid': 'sleeve-order', 'intent_id': 'entry-sleeve', 'leader_wallet': 'wallet',
             'coin': 'BTC', 'side': 'BUY', 'size': 1.0, 'filled_size': 0.0}
    # Builder API: apply_resting_order_fill(gateway, order, fill); apply each exchange fill exactly once.
    gateway.apply_resting_order_fill(order, {'side': 'BUY', 'size': 0.3, 'price': 100.0, 'copy_fill_id': 'fill-a'})
    gateway.apply_resting_order_fill(order, {'side': 'BUY', 'size': 0.2, 'price': 101.0, 'copy_fill_id': 'fill-b'})
    gateway.apply_resting_order_fill(order, {'side': 'BUY', 'size': 0.2, 'price': 101.0, 'copy_fill_id': 'fill-b'})
    sleeve = ledger.sleeve('wallet', 'BTC')
    assert sleeve['signed_size'] == 0.5
    assert sleeve['direction'] == 'LONG'
    assert set(sleeve['applied_copy_fill_ids']) == {'fill-a', 'fill-b'}
    assert ledger.sleeve('other-wallet', 'BTC')['signed_size'] == 0.0


def main():
    try:
        test_partial_resting_fills_preserve_exact_per_leader_sleeve()
    except Exception as exc:
        print('RESULT::LANE_PARTIAL_SLEEVE_FAIL | %s: %s' % (type(exc).__name__, exc))
        return 1
    print('RESULT::LANE_PARTIAL_SLEEVE_PASS')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
