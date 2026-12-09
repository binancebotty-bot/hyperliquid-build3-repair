import math
import importlib

import pytest


def _disk_alert():
    spec = importlib.util.find_spec("tools.disk_space_alert")
    assert spec is not None, "standalone disk alert module is missing"
    return importlib.import_module("tools.disk_space_alert")


class DiskUsage:
    def __init__(self, free):
        self.total = 200 * 1024**3
        self.used = self.total - free
        self.free = free


def recording_sender(sent):
    def send(message):
        sent.append(message)
        return True
    return send


def test_50_gib_boundary_alerts_only_below_threshold(tmp_path):
    audit_dir = tmp_path / "engine-audit"
    audit_dir.mkdir()
    state_path = tmp_path / "state.json"
    sent = []
    paths = []
    send = recording_sender(sent)

    def disk_usage(path):
        paths.append(path)
        return DiskUsage(50 * 1024**3)

    check_and_alert = _disk_alert().check_and_alert
    assert check_and_alert(audit_dir, state_path, send, disk_usage=disk_usage) is None
    assert sent == []
    assert paths == [audit_dir]

    disk_usage = lambda _path: DiskUsage(50 * 1024**3 - 1)
    check_and_alert(audit_dir, state_path, send, disk_usage=disk_usage)
    assert len(sent) == 1
    assert "below 50" in sent[0]

    assert check_and_alert(audit_dir, state_path, send, disk_usage=lambda _path: DiskUsage(50 * 1024**3)) is None
    check_and_alert(audit_dir, state_path, send, disk_usage=lambda _path: DiskUsage(50 * 1024**3 - 1))
    assert len(sent) == 2


def test_active_fault_is_not_resent_after_restart(tmp_path):
    audit_dir = tmp_path / "engine-audit"
    audit_dir.mkdir()
    state_path = tmp_path / "state.json"
    usage = lambda _path: DiskUsage(40 * 1024**3)
    sent = []
    check_and_alert = _disk_alert().check_and_alert
    send = recording_sender(sent)

    check_and_alert(audit_dir, state_path, send, disk_usage=usage)
    check_and_alert(audit_dir, state_path, send, disk_usage=usage)

    assert len(sent) == 1


def test_failed_delivery_is_not_persisted_and_is_retried(tmp_path):
    audit_dir = tmp_path / "engine-audit"
    audit_dir.mkdir()
    state_path = tmp_path / "state.json"
    usage = lambda _path: DiskUsage(40 * 1024**3)
    module = _disk_alert()

    with pytest.raises(module.DeliveryError):
        module.check_and_alert(audit_dir, state_path, lambda _message: False, disk_usage=usage)
    assert not state_path.exists()

    sent = []
    module.check_and_alert(audit_dir, state_path, recording_sender(sent), disk_usage=usage)
    assert len(sent) == 1
    assert state_path.exists()


@pytest.mark.parametrize("reading", [math.nan, None, -1])
def test_invalid_disk_reading_sends_alert_and_records_only_after_delivery(tmp_path, reading):
    audit_dir = tmp_path / "engine-audit"
    audit_dir.mkdir()
    state_path = tmp_path / "state.json"
    sent = []

    _disk_alert().check_and_alert(audit_dir, state_path, recording_sender(sent), disk_usage=lambda _path: DiskUsage(reading))

    assert len(sent) == 1
    assert "unavailable" in sent[0].lower()
    assert state_path.exists()


def test_unreadable_disk_sends_alert_instead_of_clearing_fault(tmp_path):
    audit_dir = tmp_path / "engine-audit"
    audit_dir.mkdir()
    state_path = tmp_path / "state.json"
    sent = []

    def unreadable(_path):
        raise OSError("drive unavailable")

    _disk_alert().check_and_alert(audit_dir, state_path, recording_sender(sent), disk_usage=unreadable)

    assert len(sent) == 1
    assert "unavailable" in sent[0].lower()
    assert state_path.exists()
