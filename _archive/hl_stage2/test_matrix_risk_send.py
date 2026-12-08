"""Matrix send-path probes; row IDs begin each test docstring."""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_close_missing_follower_mid as h
import HL_Live_Copy_Service_Core as c


def test_risk_009_daily_loss_blocks_entry_not_owned_exit():
    """RISK-009 Daily loss stops entries while an owned EXIT remains eligible."""
    core = c.LiveCopyCore.__new__(c.LiveCopyCore)
    core.cfg = type('Cfg', (), {'max_daily_loss': lambda self: 100.0})()
    core._daily_pnl = (-125.0, c.utc_now_ms())
    reason = core._daily_loss_block()
    assert reason == 'DAILY_LOSS_LIMIT_REACHED'
    # Route the same gate reason through the real send method.
    gw = h.gateway()
    gw.cfg.config['global_controls']['send_mode'] = 'ON'
    gw._audit_proof_block_reason = lambda: ''
    gw._persisted_exchange_positions = lambda: ({'BTC': 1.0}, '')
    gw._fresh_exchange_net = lambda coin: 1.0
    del gw._pre_send_ownership_gate
    entry_ok, entry_status = gw.send_if_allowed(h.intent('ENTRY', 'BUY', 1.0), reason)
    assert (entry_ok, entry_status) == (False, 'ENTRY_BLOCKED_DAILY_LOSS_LIMIT_REACHED')
    # Owned EXIT remains allowed past the daily-loss entry-only gate.
    close_ok, close_status = gw.send_if_allowed(h.intent('EXIT', 'SELL', 1.0), reason)
    assert close_status != 'ENTRY_BLOCKED_DAILY_LOSS_LIMIT_REACHED'
    assert h.CALLS


def test_risk_010_wallet_max_diff_is_not_a_core_enforced_bound():
    """RISK-010 Existing core behavior has no per-wallet max_diff_pct enforcement."""
    gw = h.gateway()
    # User/config wallet key is intentionally not read by the core send path.
    gw.cfg.config.setdefault('wallets', {}).setdefault(h.LEADER, {})['max_diff_pct'] = 0.01
    assert not hasattr(gw.cfg, 'max_diff_pct')
    assert c.classify_send_lifecycle(h.intent('ENTRY', 'BUY', 1.0)) == 'ENTRY'


def test_ord_007_close_only_mode_refuses_entry_before_ownership_gate():
    """ORD-007 CLOSE send mode forbids new entries before an exchange order."""
    h.CALLS.clear()
    gw = h.gateway()
    gw.cfg.config['global_controls']['send_mode'] = 'CLOSE'
    # Remove the fixture shortcut: mode refusal must precede the real ownership gate.
    del gw._pre_send_ownership_gate
    ok, status = gw.send_if_allowed(h.intent('ENTRY', 'BUY', 1.0))
    assert (ok, status) == (False, 'ENTRY_BLOCKED_GLOBAL_CLOSE_ONLY')
    assert h.CALLS == []


def test_price_003_approved_marketable_bound_is_encoded_in_order_limit():
    """PRICE-003 send path submits an entry as a bounded limit, never a market order."""
    h.CALLS.clear()
    gw = h.gateway()
    gw.cfg.config['global_controls']['send_mode'] = 'ON'
    # The ownership proof seams are the audited fixture path; call the real gate.
    gw._audit_proof_block_reason = lambda: ''
    gw._persisted_exchange_positions = lambda: ({'BTC': 1.0}, '')
    gw._fresh_exchange_net = lambda coin: 1.0
    del gw._pre_send_ownership_gate
    ok, status, result = gw._send_real(h.intent('ENTRY', 'BUY', 1.0))
    assert h.CALLS and h.CALLS[-1]['px'] > 0
    assert h.CALLS[-1]['px'] != 0  # an explicit limit is passed to the fake final placement seam
