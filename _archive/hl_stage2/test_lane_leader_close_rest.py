"""A resting close is cancelled before normal close replacement, with its reservation held."""
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
_TMP = Path(tempfile.mkdtemp(prefix='resting_close_'))
os.environ['HL_LIVE_ENV_FILE'] = str(_TMP / 'no-env-file')
os.environ['HL_ENABLE_LIVE_SEND'] = '0'
import HL_Live_Copy_Service_Core as c


def test_leader_close_replaces_resting_close_without_double_sale():
    ledger = c.ManualLedger(path=_TMP / 'ledger.json')
    assert ledger.reserve_close('wallet|BTC', 'close-1', 1.0, 1.0) == 1.0
    gateway = c.SenderGateway.__new__(c.SenderGateway)
    gateway.ledger = ledger
    gateway.owed = c.OwedCloseQueue(path=_TMP / 'owed.json')
    events = []
    resting = {'oid': 'close-order', 'intent_id': 'close-1', 'state': 'open', 'side': 'SELL',
               'size': 1.0, 'filled_size': 0.0}
    # Builder API: reconcile_resting_order_after_leader_close(gateway, order, leader_fill).
    result = gateway.reconcile_resting_order_after_leader_close(
        resting, {'side': 'SELL', 'size': 1.0}, on_cancel=lambda: events.append('cancel'),
        on_normal_close=lambda size: events.append(('close', size)))
    assert events[0] == 'cancel'
    assert ledger.reserve_close('wallet|BTC', 'replacement', 1.0, 1.0) == 0.0
    assert events.count('cancel') == 1
    assert events.count(('close', 1.0)) == 1
    assert result['sell_count'] == 1
    assert 'close-1' not in ledger._close_reserved()


def main():
    try:
        test_leader_close_replaces_resting_close_without_double_sale()
    except Exception as exc:
        print('RESULT::LANE_LEADER_CLOSE_REST_FAIL | %s: %s' % (type(exc).__name__, exc))
        return 1
    print('RESULT::LANE_LEADER_CLOSE_REST_PASS')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
