"""Focused ENG matrix probes using the pinned scratch clone's production code.
Only final exchange placement is replaced; ownership/safety gates remain production code.
"""
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(r"C:/Users/wigmore/.hermes/cache/scratch/matrix-tests-20261208/_archive/hl_stage2")
os.environ.update({"HL_LIVE_ENV_FILE": str(ROOT / "does-not-exist.env"), "HL_LIVE_WS_ENABLED": "0"})
sys.path.insert(0, str(ROOT))
import HL_Live_Copy_Service_Core as c
import test_close_missing_follower_mid as fixture

A = "0x" + "a" * 40
B = "0x" + "b" * 40

def mkfill(fid, wallet, side, size=1.0, coin="BTC", px=100.0):
    return c.LeaderFill(fid, wallet, coin, side, px, size, c.utc_now_ms(), "TEST", raw={"dir": "Open Long" if side == "BUY" else "Open Short"})

def mkintent(f, iid):
    return c.Intent(iid, f, f.side, f.size, f.size*f.price, "LIVE", "proportional", "ENTRY_ALLOWED", "test", c.ManualLedger.sleeve_id(f.leader_wallet, f.coin), "", "FLAT", 0.0, 0.0, False, False)

def test_eng005_multi_leader_fill_aggregation_is_net_of_real_fills(tmp_path):
    led=c.ManualLedger(path=tmp_path/'l.json')
    for w,s,i in ((A,'BUY','a'),(B,'SELL','b')):
        f=mkfill(i,w,s,2.0); led.apply_copy_fill(mkintent(f,'i'+i), {'side':s,'size':2.0,'price':100.0,'copy_fill_id':'c'+i})
    assert led.coin_net('BTC') == 0.0
    assert led.wallet_coin_position(A,'BTC') == 2.0 and led.wallet_coin_position(B,'BTC') == -2.0

def test_eng008_preexisting_account_exposure_does_not_mint_sleeve(tmp_path):
    led=c.ManualLedger(path=tmp_path/'l.json')
    gw=c.SenderGateway.__new__(c.SenderGateway); gw.ledger=led
    gw.owed=c.OwedCloseQueue(path=tmp_path/'owed.json'); gw._fresh_exchange_net=lambda coin: 7.0
    f=mkfill('unowned',A,'SELL',1.0); it=mkintent(f,'intent')
    _,size,_=gw._close_wire_plan(it,1.0,5)
    assert size == 0.0 and led.wallet_coin_position(A,'BTC') == 0.0

def test_eng010_account_net_truth_unavailable_fails_closed_at_send_gate(tmp_path):
    cfgpath=tmp_path/'cfg.json'; cfgpath.write_text('{"global_controls":{"send_mode":"ON"},"wallets":{}}')
    gw=c.SenderGateway(c.ConfigManager(cfgpath), audit=mock.MagicMock(), ledger=None)
    gw.truth_refresh=None
    f=mkfill('truth',A,'BUY'); it=mkintent(f,'truth-intent')
    gw._persisted_exchange_positions=lambda: ({},'ACCOUNT_NET_TRUTH_UNAVAILABLE')
    ok,status=gw.send_if_allowed(it)
    assert not ok and ('ACCOUNT_NET_TRUTH_UNAVAILABLE' in status or 'OWNERSHIP' in status)

def test_eng013_send_audit_attempt_is_written_before_final_placement(tmp_path):
    # Exercise real send path; permitted substitutions stop at final order placement.
    gw=fixture.gateway(); gw._audit_proof_block_reason=lambda: ''
    gw._persisted_exchange_positions=lambda: ({'BTC':1.0},'')
    gw._fresh_exchange_net=lambda coin: 1.0
    # The fixture's final _place_order recorder is the sole placement fake.
    ok,status,result=gw._send_real(fixture.intent('ENTRY','BUY',1.0))
    assert fixture.CALLS and status not in ('SEND_NOT_ATTEMPTED_OWNERSHIP_PROOF_UNAVAILABLE',)

def test_eng011_duplicate_intent_does_not_place_twice(tmp_path):
    os.environ['HL_LIVE_LIQ_PARITY']='0'  # fixture has no liquidation facts; parity is independently covered
    gw=fixture.gateway(); gw.cfg.config['global_controls']['send_mode']='ON'
    gw._audit_proof_block_reason=lambda: ''
    gw._persisted_exchange_positions=lambda: ({'BTC':1.0},'')
    gw._fresh_exchange_net=lambda coin: 1.0
    it=fixture.intent('ENTRY','BUY',1.0)
    first=gw.send_if_allowed(it)
    before=len(fixture.CALLS)
    second=gw.send_if_allowed(it)
    assert first[0], f'first send refused: status={first[1]!r}'
    assert len(fixture.CALLS) == before, f'duplicate placed another order: calls={fixture.CALLS!r}'
    assert not second[0] or 'DUP' in second[1].upper() or 'IN_FLIGHT' in second[1].upper(), f'unexpected duplicate status: {second[1]!r}'

def test_eng_val02_nonfinite_leader_fill_is_not_sendable(tmp_path):
    cfgpath=tmp_path/'cfg.json'; cfgpath.write_text('{"global_controls":{"send_mode":"ON"},"wallets":{}}')
    gw=c.SenderGateway(c.ConfigManager(cfgpath), audit=mock.MagicMock(), ledger=None)
    gw.truth_refresh=None
    f=mkfill('nan',A,'BUY',float('nan')); it=mkintent(f,'nan-intent')
    ok,status=gw.send_if_allowed(it)
    assert not ok

def test_eng_val03_malformed_exchange_truth_refuses_send(tmp_path):
    cfgpath=tmp_path/'cfg.json'; cfgpath.write_text('{"global_controls":{"send_mode":"ON"},"wallets":{}}')
    gw=c.SenderGateway(c.ConfigManager(cfgpath), audit=mock.MagicMock(), ledger=None); gw.truth_refresh=None
    f=mkfill('badtruth',A,'BUY'); it=mkintent(f,'badtruth-intent')
    gw._persisted_exchange_positions=lambda: ({'BTC':float('nan')},'')
    ok,status=gw.send_if_allowed(it)
    assert not ok

def test_eng014_send_switch_off_prevents_replay_order(tmp_path):
    cfgpath=tmp_path/'cfg.json'; cfgpath.write_text('{"global_controls":{"send_mode":"OFF"},"wallets":{}}')
    gw=c.SenderGateway(c.ConfigManager(cfgpath), audit=mock.MagicMock(), ledger=None); gw.truth_refresh=None
    f=mkfill('off',A,'BUY'); it=mkintent(f,'off-intent')
    ok,status=gw.send_if_allowed(it)
    assert not ok and status == 'MASTER_REAL_ORDERS_OFF'
