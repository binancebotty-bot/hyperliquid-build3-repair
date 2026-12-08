#!/usr/bin/env python3
"""Prove global send ON reaches the sender and OFF never writes an order.

Run: python -u test_send_on_vs_off_order.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
RESULTS = []
WALLET = '0x' + 'a' * 40


def check(name: str, condition: bool, detail: str = '') -> None:
    RESULTS.append((name, bool(condition)))
    print('RESULT::%s_%s%s' % (name, 'PASS' if condition else 'FAIL', (' | ' + detail) if detail and not condition else ''))


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix='send_order_'))
    os.environ.update({
        'HL_LIVE_AUDIT_DIR': str(tmp),
        'HL_LEADER_NETWORK': 'testnet',
        'HL_FOLLOWER_NETWORK': 'testnet',
        'HL_LIVE_ENV_FILE': str(tmp / 'none.env'),
        'HL_LIVE_SCOPE_SWEEP_THREAD': '0',
        'HL_LIVE_MIN_EXCHANGE_ORDER_GAP_MS': '0',
    })
    os.environ.pop('HL_LIVE_MOCK_SEND', None)
    import HL_Live_Copy_Service_Core as c

    def configure(mode: str) -> None:
        c.atomic_write_json(c.LIVE_CONFIG_FILE, {
            'auto_send_enabled': True,
            'global_controls': {'send_mode': mode},
            'wallets': {WALLET: {'enabled': True, 'mode': 'ON', 'copy_mode': 'fixed', 'fixed_notional': 12}},
        })

    fill = c.LeaderFill('send-order-fill', WALLET, 'BTC', 'BUY', 100.0, 1.0, c.utc_now_ms(), 'TEST')
    order = c.Intent('send-order-intent', fill, 'BUY', 1.0, 100.0, 'ON', 'fixed', 'ENTRY_ALLOWED', 'ENTRY',
                     'sleeve:%s:BTC' % WALLET, '', 'FLAT', 0.0, 0.0, False, False, c.utc_now_ms(), 'lifecycle=ENTRY')

    def gateway():
        g = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), c.ManualLedger(path=tmp / 'ledger.json'))
        g.sender_key_invalid = False
        g._pre_send_ownership_gate = lambda _intent: (True, {})
        g.leader_reduced_since = lambda _fill: 0
        g._pending_close_for_add = lambda _intent: None
        g._close_fault_block = lambda _intent: ''
        g._one_sided_book_block = lambda _intent: ''
        g.cfg.liq_parity_enabled = lambda: False
        return g

    configure('ON')
    sent = []
    on_gateway = gateway()
    on_gateway._send_real = lambda intent, timing: (sent.append((intent, timing)) or (True, 'ORDER_SENT', {'exchange_called': True, 'oid': 'test-order'}))
    on_result = on_gateway.send_if_allowed(order)
    on_effective = on_gateway.cfg.master_switch_now()
    check('SEND_ON_EFFECTIVE_TRUE_CALLS_SENDER_ONCE_WITH_ORDER', on_effective is True and len(sent) == 1 and sent[0][0] is order and on_result == (True, 'ORDER_SENT'),
          'effective=%s calls=%d result=%s' % (on_effective, len(sent), on_result))

    configure('OFF')
    off_sent = []
    off_gateway = gateway()
    off_gateway._send_real = lambda intent, timing: (off_sent.append((intent, timing)) or (True, 'ORDER_SENT', {'exchange_called': True, 'oid': 'unexpected'}))
    off_result = off_gateway.send_if_allowed(order)
    check('SEND_OFF_CALLS_NO_SENDER_AND_WRITES_NO_ORDER', off_gateway.cfg.master_switch_now() is False and not off_sent and off_result == (False, 'MASTER_REAL_ORDERS_OFF'),
          'effective=%s calls=%d result=%s' % (off_gateway.cfg.master_switch_now(), len(off_sent), off_result))

    failed = [name for name, ok in RESULTS if not ok]
    print('TOTAL=%d FAILED=%d' % (len(RESULTS), len(failed)))
    raise SystemExit(1 if failed else 0)


if __name__ == '__main__':
    main()
