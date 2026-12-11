"""Blind engine proof: a snapshot that is stale, missing or with a failed spot read turns the banner red and
reaches the alert sender once per fault until it clears. Fake sender only; nothing reaches Telegram.

Blind = the engine cannot read its own exchange snapshot (e.g. HL_USER_WALLET missing, so the snapshot never refreshes).
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import run_watchdog as wd  # noqa: E402
from engine_watchdog import apply_banner_health  # noqa: E402

NOW = dt.datetime(2026, 12, 10, 12, 0, 0, tzinfo=dt.timezone.utc)
STALE_MSG = "exchange snapshot older than 2 minutes"
MISSING_MSG = "exchange snapshot created_at missing or unparseable"
SPOT_MSG = "exchange snapshot spot USDC read not ok"


def _audit(tmp_path):
    audit = tmp_path / "audit"
    (audit / "append_only").mkdir(parents=True)
    (audit / "append_only" / "reconciliation.csv").write_text("intent_id,terminal_state,action,ts\n", encoding="utf-8")
    env = tmp_path / "engine.env"
    env.write_text("HL_TESTNET_AGENT_PRIVATE_KEY=fake-test-value\n"
                   "HL_TESTNET_ACCOUNT_ADDRESS=0x" + "1" * 40 + "\n", encoding="utf-8")
    return audit, env


def _snapshot(audit, created_at=None, spot_ok=True):
    payload = {"spot_usdc_read_ok": spot_ok}
    if created_at is not None:
        payload["created_at"] = created_at.isoformat()
    (audit / "exchange_account_snapshot.json").write_text(json.dumps(payload), encoding="utf-8")


def _engine_banner(audit, at):
    """The engine writes its banner red items each cycle, atomically, with a timestamp. Here: no red items."""
    tmp = audit / "banner_red_state.json.tmp"
    tmp.write_text(json.dumps({"written_at_ms": int(at.timestamp() * 1000), "red": []}), encoding="utf-8")
    tmp.replace(audit / "banner_red_state.json")


def _cycle(audit, env, sent, at):
    _engine_banner(audit, at)
    wd.write_once(audit, at, env, alert_sender=lambda m: sent.append(m) or True)
    return json.loads((audit / "watchdog_status.json").read_text(encoding="utf-8"))


def _banner(status, at):
    banner = {"health": {"level": "green", "text": "OK"}}
    apply_banner_health(banner, status, at)
    return banner["health"]


def test_stale_snapshot_turns_banner_red_and_alerts_once_until_clear(tmp_path):
    audit, env = _audit(tmp_path)
    sent = []
    _snapshot(audit, created_at=NOW - dt.timedelta(hours=10))  # blind for hours
    status = _cycle(audit, env, sent, NOW)
    assert status["state"] == "RED" and STALE_MSG in status["alerts"]
    health = _banner(status, NOW)
    assert health["level"] == "red" and STALE_MSG in health["text"]
    assert len(sent) == 1 and STALE_MSG in sent[0]

    status = _cycle(audit, env, sent, NOW + dt.timedelta(seconds=30))
    assert len(sent) == 1, "the same stale fault must not be resent on every cycle"
    assert _banner(status, NOW + dt.timedelta(seconds=30))["level"] == "red"

    _snapshot(audit, created_at=NOW + dt.timedelta(seconds=60))  # engine reads again
    status = _cycle(audit, env, sent, NOW + dt.timedelta(seconds=60))
    assert status["state"] == "GREEN" and _banner(status, NOW + dt.timedelta(seconds=60))["level"] == "green"
    assert len(sent) == 1, "clearing sends nothing"

    _snapshot(audit, created_at=NOW)  # blind again, 3 min later
    later = NOW + dt.timedelta(minutes=3)
    status = _cycle(audit, env, sent, later)
    assert STALE_MSG in status["alerts"] and len(sent) == 2, "a fault that clears and returns alerts again"


def test_missing_snapshot_turns_banner_red_and_alerts(tmp_path):
    audit, env = _audit(tmp_path)  # no snapshot file: the engine never wrote one (blind from startup)
    sent = []
    status = _cycle(audit, env, sent, NOW)
    assert status["state"] == "RED" and MISSING_MSG in status["alerts"]
    assert _banner(status, NOW)["level"] == "red"
    assert len(sent) == 1 and MISSING_MSG in sent[0]
    _cycle(audit, env, sent, NOW + dt.timedelta(seconds=30))
    assert len(sent) == 1


def test_fresh_snapshot_with_failed_spot_read_turns_banner_red_and_alerts(tmp_path):
    audit, env = _audit(tmp_path)
    sent = []
    _snapshot(audit, created_at=NOW, spot_ok=False)  # fresh timestamp but the engine could not read spot USDC
    status = _cycle(audit, env, sent, NOW)
    assert status["state"] == "RED" and SPOT_MSG in status["alerts"]
    assert _banner(status, NOW)["level"] == "red"
    assert len(sent) == 1 and SPOT_MSG in sent[0]


def test_watchdog_status_is_never_green_while_snapshot_is_stale(tmp_path):
    audit, env = _audit(tmp_path)
    sent = []
    _snapshot(audit, created_at=NOW - dt.timedelta(minutes=2, seconds=1))
    status = _cycle(audit, env, sent, NOW)
    assert status["state"] == "RED", "one second past the 2-minute limit must not be green"
