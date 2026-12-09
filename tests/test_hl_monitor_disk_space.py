import csv
import json
import shutil

from tools import hl_monitor


def _audit_inputs(directory):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "live_integrity_status.json").write_text(json.dumps({
        "status": "GREEN", "reasons": [], "hard_copy_invariant": {"counts": {}, "rows": []},
    }), encoding="utf-8")
    append_only = directory / "append_only"
    append_only.mkdir()
    with (append_only / "reconciliation.csv").open("w", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerow(["status", "terminal_state", "action"])
    (directory / "watchdog_status.json").write_text(json.dumps({
        "state": "GREEN", "alerts": [], "written_at": "2026-12-09T00:00:00Z",
    }), encoding="utf-8")


def test_low_engine_drive_space_alerts_once_and_clears_on_recovery(tmp_path, monkeypatch):
    audit_dir = tmp_path / "audit"
    _audit_inputs(audit_dir)
    config = {"audit_dir": audit_dir}
    state = {}
    sent = []
    monkeypatch.setattr(hl_monitor, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(hl_monitor, "telegram_push_text", lambda _config, message: sent.append(message) or True)
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: shutil._ntuple_diskusage(
        total=100 * 1024**3, used=60 * 1024**3, free=40 * 1024**3,
    ))

    first = hl_monitor.process_red_faults(config, state)
    second = hl_monitor.process_red_faults(config, state)
    assert any("free disk space" in alert.lower() for alert in first)
    assert second == first
    assert sum("free disk space" in message.lower() for message in sent) == 1

    monkeypatch.setattr(shutil, "disk_usage", lambda _path: shutil._ntuple_diskusage(
        total=100 * 1024**3, used=40 * 1024**3, free=60 * 1024**3,
    ))
    recovered = hl_monitor.process_red_faults(config, state)
    assert not any("free disk space" in alert.lower() for alert in recovered)

    monkeypatch.setattr(shutil, "disk_usage", lambda _path: shutil._ntuple_diskusage(
        total=100 * 1024**3, used=60 * 1024**3, free=40 * 1024**3,
    ))
    hl_monitor.process_red_faults(config, state)
    assert sum("free disk space" in message.lower() for message in sent) == 2


def test_free_disk_threshold_defaults_to_50_gb(tmp_path, monkeypatch):
    audit_dir = tmp_path / "audit"
    _audit_inputs(audit_dir)
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: shutil._ntuple_diskusage(
        total=100 * 1024**3, used=51 * 1024**3, free=49 * 1024**3,
    ))
    faults = hl_monitor.collect_red_faults({"audit_dir": audit_dir})
    assert any("free disk space" in alert.lower() for alert in faults.values())


def test_free_disk_threshold_can_be_configured(tmp_path, monkeypatch):
    audit_dir = tmp_path / "audit"
    _audit_inputs(audit_dir)
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: shutil._ntuple_diskusage(
        total=100 * 1024**3, used=60 * 1024**3, free=40 * 1024**3,
    ))
    faults = hl_monitor.collect_red_faults({"audit_dir": audit_dir, "min_free_disk_gb": 30})
    assert not any("free disk space" in alert.lower() for alert in faults.values())
