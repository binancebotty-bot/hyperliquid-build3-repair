"""Resting close quantity remains owed and is never sold twice."""
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
_TMP = Path(tempfile.mkdtemp(prefix='owed_resting_'))
os.environ['HL_LIVE_ENV_FILE'] = str(_TMP / 'no-env-file')
os.environ['HL_ENABLE_LIVE_SEND'] = '0'
import HL_Live_Copy_Service_Core as c


def test_owed_accounting_includes_resting_close_and_prevents_duplicate_sale():
    gateway = c.SenderGateway.__new__(c.SenderGateway)
    gateway.ledger = c.ManualLedger(path=_TMP / 'ledger.json')
    gateway.owed = c.OwedCloseQueue(path=_TMP / 'owed.json')
    resting = {'oid': 'owed-1', 'state': 'open', 'side': 'SELL', 'size': 0.6, 'filled_size': 0.2}
    # Builder API: resting_close_owed_quantity(gateway, wallet, coin, order).
    owed_before = gateway.resting_close_owed_quantity('wallet', 'BTC', resting)
    assert owed_before == 0.6
    # Builder API: send_owed_close_once(gateway, wallet, coin, amount, send).
    sold = []
    first = gateway.send_owed_close_once('wallet', 'BTC', 0.6, lambda amount: sold.append(amount) or amount)
    second = gateway.send_owed_close_once('wallet', 'BTC', 0.6, lambda amount: sold.append(amount) or amount)
    assert first == 0.6
    assert second == 0.0
    assert sum(sold) == 0.6


def main():
    try:
        test_owed_accounting_includes_resting_close_and_prevents_duplicate_sale()
    except Exception as exc:
        print('RESULT::LANE_OWED_RESTING_FAIL | %s: %s' % (type(exc).__name__, exc))
        return 1
    print('RESULT::LANE_OWED_RESTING_PASS')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
