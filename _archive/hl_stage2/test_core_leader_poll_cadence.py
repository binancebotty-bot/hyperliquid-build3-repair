import os
import tempfile
from pathlib import Path

import HL_Live_Copy_Service_Core as core


def make_engine(config):
    td = tempfile.TemporaryDirectory()
    path = Path(td.name) / "live_config.json"
    core.atomic_write_json(path, config)
    engine = core.LiveCopyCore()
    engine.cfg = core.ConfigManager(path)
    engine.ws.enabled = True
    engine.ws._socket_open = True
    engine.wallets = ["0x" + "1" * 40]
    engine.ws._subscribed = set(engine.wallets)
    return td, engine


def test_effective_leader_poll_default_is_60(monkeypatch):
    monkeypatch.delenv("HL_LIVE_LEADER_POLL_INTERVAL_SEC", raising=False)
    td, engine = make_engine({"wallets": {}, "global_controls": {}})
    try:
        assert engine.leader_poll_interval_sec() == 60.0
    finally:
        td.cleanup()


def test_operator_config_override_wins(monkeypatch):
    monkeypatch.delenv("HL_LIVE_LEADER_POLL_INTERVAL_SEC", raising=False)
    td, engine = make_engine({"wallets": {}, "global_controls": {"leader_poll_interval_sec": 45}})
    try:
        assert engine.leader_poll_interval_sec() == 45.0
    finally:
        td.cleanup()
