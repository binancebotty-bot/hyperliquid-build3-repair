"""Offline step-1 tests: physical order identity and write-before-send evidence."""
import ast
import csv
from pathlib import Path
from types import SimpleNamespace

import pytest

import HL_Live_Copy_Service_Core as c


def rows(path):
    if not path.exists():
        return []
    with path.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


@pytest.fixture
def wire(monkeypatch, tmp_path):
    monkeypatch.setattr(c, 'FOLLOWER_NETWORK', 'testnet')
    monkeypatch.setattr(c, 'SEND_ATTEMPTS_CSV', tmp_path / 'send_attempts.csv')
    monkeypatch.setattr(c, '_sdk_cloid', lambda raw: raw)
    mode = ['ON']
    gateway = SimpleNamespace(
        cfg=SimpleNamespace(send_mode_now=lambda: mode[0]),
        _reserve_exchange_order_slot=lambda: 0,
        _note_sender_key_rejection=lambda response: None,
    )
    path = c.SEND_ATTEMPTS_CSV.with_name('physical_send_attempts.csv')
    calls = []

    class Exchange:
        def order(self, coin, buy, size, px, order_type, reduce_only=False, cloid=None):
            calls.append((cloid, rows(path)))
            return {'status': 'ok', 'response': {'data': {'statuses': [{'filled': {'oid': 77}}]}}}

    def send(exchange=None, **kwargs):
        return c.SenderGateway._place_order(gateway, exchange or Exchange(), 'BTC', False, 0.25, 100.0,
                                            'Ioc', False, lifecycle='EXIT', **kwargs)

    return send, calls, path, mode


def test_retry_gets_distinct_wire_cloids_and_prepared_rows(wire):
    send, calls, path, _ = wire
    send()
    send()
    assert len(calls) == 2
    assert all(cloid and cloid.startswith('0x') and len(cloid) == 34 for cloid, _ in calls)
    assert calls[0][0] != calls[1][0]
    for cloid, before in calls:
        assert before[-1]['status'] == 'pending_send'
        assert before[-1]['cloid'] == cloid
    result = rows(path)
    assert [r['status'] for r in result] == ['pending_send', 'ORDER_FILLED'] * 2
    assert result[0]['attempt_id'] == result[1]['attempt_id']
    assert result[2]['attempt_id'] == result[3]['attempt_id']
    assert result[0]['attempt_id'] != result[2]['attempt_id']
    assert result[1]['exchange_order_id'] == '77'


def test_primary_cloid_is_preserved_and_journal_linked(wire):
    send, calls, path, _ = wire
    cloid = c.generate_cloid('initial')
    intent = SimpleNamespace(intent_id='initial', sleeve_id='s', position_id='p',
                             wallet_position_before=1, coin_net_before=1,
                             fill=SimpleNamespace(leader_fill_id='f', leader_wallet='leader', coin='BTC'))
    send(cloid=cloid, timing={'_physical_context': c.SenderGateway._physical_order_context(intent)})
    assert calls[0][0] == cloid
    result = rows(path)
    assert len(result) == 2
    assert all(r['intent_id'] == 'initial' and r['sleeve_id'] == 's' and r['position_id'] == 'p' for r in result)
    assert all(c.generate_attempt_id('initial') in r['notes'] for r in result)


def test_unsupported_sdk_never_sends(wire):
    send, calls, path, _ = wire

    class Unsupported:
        def order(self, coin, buy, size, px, order_type, reduce_only=False):
            calls.append('unsafe')

    with pytest.raises(RuntimeError, match='CLOID_UNSUPPORTED'):
        send(Unsupported())
    assert calls == []
    result = rows(path)
    assert result[-1]['status'] == 'SEND_NOT_ATTEMPTED_CLOID_UNSUPPORTED'


def test_failed_prepared_write_never_sends(wire, monkeypatch):
    send, calls, _, _ = wire

    def fail(*args, **kwargs):
        raise OSError('disk full')

    monkeypatch.setattr(c, 'append_csv', fail)
    with pytest.raises(OSError, match='disk full'):
        send()
    assert calls == []


def test_ambiguous_exchange_exception_is_not_absence(wire):
    send, calls, path, _ = wire

    class Ambiguous:
        def order(self, *args, **kwargs):
            calls.append(kwargs['cloid'])
            raise TimeoutError('reply lost')

    with pytest.raises(TimeoutError, match='reply lost'):
        send(Ambiguous())
    assert len(calls) == 1
    result = rows(path)
    assert [r['status'] for r in result] == ['pending_send', 'ORDER_UNKNOWN']
    assert result[0]['cloid'] == result[1]['cloid'] == calls[0]


def test_failed_final_write_does_not_turn_exchange_success_into_retry(wire, monkeypatch):
    send, calls, path, _ = wire
    real_append = c.append_csv

    def fail_final(path, fields, row):
        if row['status'] != 'pending_send':
            raise OSError('disk full after send')
        real_append(path, fields, row)

    monkeypatch.setattr(c, 'append_csv', fail_final)
    monkeypatch.setattr(c, 'log_error', lambda *args: None)
    response = send()
    assert response['status'] == 'ok'
    assert len(calls) == 1
    assert [r['status'] for r in rows(path)] == ['pending_send']


def test_off_blocks_before_wire(wire):
    send, calls, path, mode = wire
    mode[0] = 'OFF'
    with pytest.raises(RuntimeError, match='MASTER_REAL_ORDERS_OFF'):
        send()
    assert calls == []
    assert rows(path) == []


def test_close_only_blocks_entries(wire):
    _, calls, path, mode = wire
    mode[0] = 'CLOSE'
    gateway = SimpleNamespace(cfg=SimpleNamespace(send_mode_now=lambda: mode[0]),
                              _reserve_exchange_order_slot=lambda: 0)
    class Exchange:
        def order(self, *args, **kwargs):
            calls.append('unsafe')
    with pytest.raises(RuntimeError, match='ENTRY_BLOCKED_GLOBAL_CLOSE_ONLY'):
        c.SenderGateway._place_order(gateway, Exchange(), 'BTC', True, 1, 100, 'Ioc', False, lifecycle='ENTRY')
    assert calls == [] and rows(path) == []


def test_all_core_order_callers_pass_intent_context():
    tree = ast.parse(Path(c.__file__).read_text(encoding='utf-8-sig'))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == '_place_order']
    assert len(calls) == 7
    assert all(len(n.args) >= 8 or any(k.arg == 'timing' for k in n.keywords) for n in calls)
    assert all(not any(k.arg == 'intent' for k in n.keywords) for n in calls)


def test_journal_precedes_slot_reservation(wire, monkeypatch):
    """Slow disk work must finish before reserving the paced wire slot."""
    _, _, path, _ = wire
    seen = []

    def reserve():
        seen.append(rows(path))
        assert seen[-1][-1]['status'] == 'pending_send'
        return 0

    gateway = SimpleNamespace(cfg=SimpleNamespace(send_mode_now=lambda: 'ON'),
                              _reserve_exchange_order_slot=reserve,
                              _note_sender_key_rejection=lambda response: None)

    class Exchange:
        def order(self, *args, **kwargs):
            assert seen[-1][-1]['cloid'] == kwargs['cloid']
            return {'status': 'ok', 'response': {'data': {'statuses': [{'filled': {'oid': 81}}]}}}

    c.SenderGateway._place_order(gateway, Exchange(), 'BTC', False, 0.25, 100, 'Ioc', False, lifecycle='EXIT')
    assert len(seen) == 1 and rows(path)[-1]['status'] == 'ORDER_FILLED'
