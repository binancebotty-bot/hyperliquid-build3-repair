"""Red-first: a copy-fill claim's durable owner token must belong to the claimant that took it.

A thread that did not take the claim must never commit (write .done for) or clear a live sibling's claim, and a
failed claimant must never erase a live sibling's token."""
from __future__ import annotations

import os
import tempfile
import threading
from pathlib import Path

import pytest

_TMP = tempfile.mkdtemp(prefix="owner_token_")
_env = {
    "HL_LIVE_AUDIT_DIR": _TMP,
    "HL_LIVE_CONFIG_FILE": str(Path(_TMP) / "cfg.json"),
    "HL_LIVE_WS_ENABLED": "0",
    "HL_LIVE_AUTO_SEND_ENABLED": "0",
    "HL_LIVE_DISABLE_NETWORK_REFRESH": "1",
    "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet",
}
os.environ.update(_env)
import HL_Live_Copy_Service_Core as c  # noqa: E402


@pytest.fixture
def audit(monkeypatch, tmp_path):
    monkeypatch.setattr(c, "AUDIT_DIR", tmp_path)
    with c._INFLIGHT_CLAIMS_LOCK:
        c._INFLIGHT_CLAIMS.clear()
        c._INFLIGHT_CLAIM_TOKENS.clear()
    yield tmp_path
    with c._INFLIGHT_CLAIMS_LOCK:
        c._INFLIGHT_CLAIMS.clear()
        c._INFLIGHT_CLAIM_TOKENS.clear()


def _matcher(result: bool, expected_calls: list):
    m = c.CopyFillMatcher.__new__(c.CopyFillMatcher)

    def _match_and_apply(copy_fill, intents_by_id):
        expected_calls.append(copy_fill)
        return result

    m._match_and_apply = _match_and_apply
    return m


def _run_in_thread(fn):
    t = threading.Thread(target=fn)
    t.start()
    t.join()


def test_non_claimant_success_does_not_commit_sibling_claim(audit):
    cid = "0xabc:7"
    assert c._claim_copy_fill_process_marker(cid) is True
    live_token = c._INFLIGHT_CLAIM_TOKENS[cid]
    calls: list = []
    m = _matcher(True, calls)
    _run_in_thread(lambda: m.match_and_apply({"hash": "0xabc", "tid": 7}, {}))
    assert calls, "matcher was not reached"
    assert not (audit / "copy_fill_claims" / "0xabc_7.done").exists(), \
        "a thread that never claimed the fill wrote .done over a live sibling's claim"
    assert c._INFLIGHT_CLAIM_TOKENS.get(cid) == live_token, "sibling's live owner token was erased"


def test_failed_non_claimant_does_not_erase_live_token(audit):
    cid = "0xdef:3"
    assert c._claim_copy_fill_process_marker(cid) is True
    live_token = c._INFLIGHT_CLAIM_TOKENS[cid]
    m = _matcher(False, [])
    _run_in_thread(lambda: m.match_and_apply({"hash": "0xdef", "tid": 3}, {}))
    assert c._INFLIGHT_CLAIM_TOKENS.get(cid) == live_token
    assert cid in c._INFLIGHT_CLAIMS


def test_claimant_success_commits_its_own_token(audit):
    cid = "0x111:9"
    calls: list = []
    m = _matcher(True, calls)
    # the matcher claims inside its own call: emulate the claim the real _match_and_apply makes
    orig = m._match_and_apply

    def claim_then_apply(copy_fill, intents_by_id):
        assert c._claim_copy_fill_process_marker(cid) is True
        return orig(copy_fill, intents_by_id)

    m._match_and_apply = claim_then_apply
    assert m.match_and_apply({"hash": "0x111", "tid": 9}, {}) is True
    assert (audit / "copy_fill_claims" / "0x111_9.done").exists()
    assert cid not in c._INFLIGHT_CLAIM_TOKENS
    assert c.claim_copy_fill_process_marker(cid) is False
