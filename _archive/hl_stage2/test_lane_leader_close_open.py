"""A resting entry must be cancelled when its leader exits before it fills."""
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
_TMP = Path(tempfile.mkdtemp(prefix='resting_open_'))
os.environ['HL_LIVE_ENV_FILE'] = str(_TMP / 'no-env-file')
os.environ['HL_ENABLE_LIVE_SEND'] = '0'
import HL_Live_Copy_Service_Core as c


def test_leader_close_cancels_unfilled_resting_entry():
    ledger = c.ManualLedger(path=_TMP / 'ledger.json')
    gateway = c.SenderGateway.__new__(c.SenderGateway)
    gateway.ledger = ledger
    gateway.owed = c.OwedCloseQueue(path=_TMP / 'owed.json')
    resting = {'oid': 'entry-1', 'state': 'open', 'side': 'BUY', 'size': 1.0, 'filled_size': 0.0}
    # Builder API: reconcile_resting_order_after_leader_close(gateway, order, leader_fill).
    result = gateway.reconcile_resting_order_after_leader_close(resting, {'side': 'SELL', 'size': 1.0})
    assert result['cancelled'] is True
    assert result['close_size'] == 0.0
    assert result['sell_count'] == 0
    assert 'entry-1' not in ledger._close_reserved()


def main():
    try:
        test_leader_close_cancels_unfilled_resting_entry()
    except Exception as exc:
        print('RESULT::LANE_LEADER_CLOSE_OPEN_FAIL | %s: %s' % (type(exc).__name__, exc))
        return 1
    print('RESULT::LANE_LEADER_CLOSE_OPEN_PASS')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
