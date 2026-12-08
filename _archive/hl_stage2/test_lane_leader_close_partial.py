"""A leader exit after a partial entry fill cancels the rest and closes only owned size."""
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
_TMP = Path(tempfile.mkdtemp(prefix='resting_partial_'))
os.environ['HL_LIVE_ENV_FILE'] = str(_TMP / 'no-env-file')
os.environ['HL_ENABLE_LIVE_SEND'] = '0'
import HL_Live_Copy_Service_Core as c


def test_leader_close_cancels_rest_and_closes_filled_quantity():
    ledger = c.ManualLedger(path=_TMP / 'ledger.json')
    gateway = c.SenderGateway.__new__(c.SenderGateway)
    gateway.ledger = ledger
    gateway.owed = c.OwedCloseQueue(path=_TMP / 'owed.json')
    resting = {'oid': 'entry-2', 'state': 'open', 'side': 'BUY', 'size': 1.0, 'filled_size': 0.4}
    # Builder API: reconcile_resting_order_after_leader_close(gateway, order, leader_fill).
    result = gateway.reconcile_resting_order_after_leader_close(resting, {'side': 'SELL', 'size': 1.0})
    assert result['cancelled'] is True
    assert result['close_size'] == 0.4
    assert result['sell_count'] == 1
    assert ledger.reserve_close('wallet|BTC', 'entry-2', 0.4, 0.4) == 0.4


def main():
    try:
        test_leader_close_cancels_rest_and_closes_filled_quantity()
    except Exception as exc:
        print('RESULT::LANE_LEADER_CLOSE_PARTIAL_FAIL | %s: %s' % (type(exc).__name__, exc))
        return 1
    print('RESULT::LANE_LEADER_CLOSE_PARTIAL_PASS')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
