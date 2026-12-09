import importlib
import sys


def test_main_uses_configured_current_audit_pointer(tmp_path, monkeypatch):
    module = importlib.import_module("tools.disk_space_alert")
    audit_dir = tmp_path / "engine-audit"
    audit_dir.mkdir()
    pointer = tmp_path / "CURRENT_AUDIT_DIR"
    pointer.write_text(str(audit_dir), encoding="utf-8")
    captured = {}

    monkeypatch.setattr(module, "AUDIT_POINTER", pointer)
    monkeypatch.setattr(module, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(sys, "argv", ["disk_space_alert", "--threshold-gb", "37"])

    def capture_check(resolved_dir, state_path, send, threshold_gb):
        captured.update(
            audit_dir=resolved_dir,
            state_path=state_path,
            send=send,
            threshold_gb=threshold_gb,
        )

    monkeypatch.setattr(module, "check_and_alert", capture_check)

    module.main()

    assert captured["audit_dir"] == audit_dir
    assert captured["state_path"] == tmp_path / "state.json"
    assert captured["send"] is module.telegram_push_text
    assert captured["threshold_gb"] == 37
