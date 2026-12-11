"""Banner red items reach the alert sender: the watchdog reads the engine's banner state file.

Fake sender only. Nothing here reaches Telegram or any real destination."""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import run_watchdog as wd  # noqa: E402

NOW = dt.datetime(2026, 12, 10, 12, 0, 0, tzinfo=dt.timezone.utc)


def _ms(when):
    return int(when.timestamp() * 1000)


def _write_banner(audit, red, stamp):
    tmp = audit / "banner_red_state.json.tmp"
    tmp.write_text(json.dumps({"written_at_ms": _ms(stamp), "red": red}), encoding="utf-8")
    tmp.replace(audit / "banner_red_state.json")  # the writer's atomic replace


def _setup(tmp_path, banner=None, banner_at=None):
    audit = tmp_path / "audit"
    audit.mkdir()
    (audit / "exchange_account_snapshot.json").write_text(
        json.dumps({"created_at": NOW.isoformat(), "spot_usdc_read_ok": True}), encoding="utf-8")
    env = tmp_path / "engine.env"
    env.write_text("HL_TESTNET_AGENT_PRIVATE_KEY=fake-test-value\n"
                   "HL_TESTNET_ACCOUNT_ADDRESS=0x" + "1" * 40 + "\n", encoding="utf-8")
    if banner is not None:
        stamp = banner_at if banner_at is not None else NOW
        payload = {"written_at_ms": _ms(stamp), "red": banner}
        tmp = audit / "banner_red_state.json.tmp"
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        tmp.replace(audit / "banner_red_state.json")  # the writer's atomic replace
    return audit, env


def _run(audit, env, sent, at=NOW):
    wd.write_once(audit, at, env, alert_sender=lambda m: sent.append(m) or True)


def test_red_banner_item_alerts_once_and_resends_only_after_clearing(tmp_path):
    audit, env = _setup(tmp_path, banner=[{"text": "a close is failing"}])
    sent = []
    _run(audit, env, sent)
    assert len(sent) == 1 and "banner red: a close is failing" in sent[0]
    _run(audit, env, sent, NOW + dt.timedelta(seconds=30))
    assert len(sent) == 1, "same fault must not be resent"

    _write_banner(audit, [], NOW + dt.timedelta(seconds=60))  # the fault clears on the engine side
    _run(audit, env, sent, NOW + dt.timedelta(seconds=60))
    assert len(sent) == 1, "a cleared banner sends nothing"
    _write_banner(audit, [{"text": "a close is failing"}], NOW + dt.timedelta(seconds=90))  # it comes back
    _run(audit, env, sent, NOW + dt.timedelta(seconds=90))
    assert len(sent) == 2 and "a close is failing" in sent[1], "a fault that clears and returns alerts again"


def test_missing_banner_state_is_a_red_alert(tmp_path):
    audit, env = _setup(tmp_path)
    sent = []
    _run(audit, env, sent)
    assert sent and "banner state file missing" in sent[0]


def test_stale_banner_state_is_a_red_alert(tmp_path):
    audit, env = _setup(tmp_path, banner=[{"text": "x"}], banner_at=NOW - dt.timedelta(minutes=5))
    sent = []
    _run(audit, env, sent)
    assert sent and "banner state file stale" in sent[0]
    assert not any("banner red" in m for m in sent), "a stale file must not be trusted for red items"


def test_malformed_banner_state_is_a_red_alert(tmp_path):
    audit, env = _setup(tmp_path)
    (audit / "banner_red_state.json").write_text("{not json", encoding="utf-8")
    sent = []
    _run(audit, env, sent)
    assert sent and "banner state file unreadable" in sent[0]
