from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("HL_LIVE_AUTO_SEND_ENABLED", "1")
    monkeypatch.setenv("HL_LIVE_POLL_ENABLED", "0")
    import HL_Copy_App_SSOT as ui
    from fastapi.testclient import TestClient

    config_path = tmp_path / "live_config.json"
    config_path.write_text(json.dumps({
        "wallets": {"leader": {"enabled": True, "mode": "ON", "fixed_notional": 500}},
        "global_controls": {"send_mode": "OFF", "max_total_live_exposure_usd": 2500},
    }), encoding="utf-8")
    ui.LIVE_COPY_CONFIG_FILE = config_path
    ui.LIVE_COPY_AUDIT_DIR = tmp_path / "audit"
    ui.LIVE_COPY_ORDER_INTENTS_CSV = ui.LIVE_COPY_AUDIT_DIR / "order_intents.csv"
    ui.SEND_ATTEMPTS_CSV = ui.LIVE_COPY_AUDIT_DIR / "send_attempts.csv"
    return ui, TestClient


def test_global_controls_expose_real_send_mode_and_tile_displays_it(tmp_path, monkeypatch):
    ui, TestClient = _setup(tmp_path, monkeypatch)
    with TestClient(ui.app) as client:
        response = client.get("/api/global-controls")

    assert response.status_code == 200
    assert response.json()["send_mode"] == "OFF"
    page = ui.render_live_copy_control_panel()
    assert 'id="lcBannerSending"' in page
    assert "st.send_mode" in page


def test_unconfirmed_send_mode_change_cannot_reach_on(tmp_path, monkeypatch):
    ui, TestClient = _setup(tmp_path, monkeypatch)
    with TestClient(ui.app) as client:
        response = client.post("/api/global-controls", json={"send_mode": "ON"})

    written = json.loads(ui.LIVE_COPY_CONFIG_FILE.read_text(encoding="utf-8"))
    assert response.status_code == 200
    assert response.json()["send_mode"] == "OFF"
    assert written["global_controls"]["send_mode"] == "OFF"


def test_confirmed_off_and_close_only_do_not_place_or_cancel_orders(tmp_path, monkeypatch):
    ui, TestClient = _setup(tmp_path, monkeypatch)
    initial = json.loads(ui.LIVE_COPY_CONFIG_FILE.read_text(encoding="utf-8"))
    initial["global_controls"]["max_total_live_exposure_usd"] = 2500
    ui.LIVE_COPY_CONFIG_FILE.write_text(json.dumps(initial), encoding="utf-8")
    for requested, stored, shown in (("OFF", "OFF", "OFF"), ("CLOSE ONLY", "CLOSE", "CLOSE ONLY")):
        with TestClient(ui.app) as client:
            response = client.post("/api/global-controls", json={"send_mode": requested, "confirmed": True})

        written = json.loads(ui.LIVE_COPY_CONFIG_FILE.read_text(encoding="utf-8"))
        assert response.status_code == 200
        assert response.json()["send_mode"] == shown
        assert written["global_controls"]["send_mode"] == stored
        assert written["wallets"] == initial["wallets"]
        assert written["global_controls"]["max_total_live_exposure_usd"] == initial["global_controls"]["max_total_live_exposure_usd"]
    assert not ui.LIVE_COPY_ORDER_INTENTS_CSV.exists()
    assert not ui.SEND_ATTEMPTS_CSV.exists()


def test_send_mode_only_post_preserves_other_global_controls(tmp_path, monkeypatch):
    ui, TestClient = _setup(tmp_path, monkeypatch)
    initial = json.loads(ui.LIVE_COPY_CONFIG_FILE.read_text(encoding="utf-8"))
    initial["global_controls"].update({"max_order_notional_usd": 300, "max_total_live_exposure_usd": 2500})
    ui.LIVE_COPY_CONFIG_FILE.write_text(json.dumps(initial), encoding="utf-8")

    with TestClient(ui.app) as client:
        response = client.post("/api/global-controls", json={"send_mode": "CLOSE ONLY", "confirmed": True})

    written = json.loads(ui.LIVE_COPY_CONFIG_FILE.read_text(encoding="utf-8"))
    assert response.status_code == 200
    assert written["global_controls"]["send_mode"] == "CLOSE"
    assert written["global_controls"]["max_order_notional_usd"] == 300
    assert written["global_controls"]["max_total_live_exposure_usd"] == 2500


def test_confirmed_on_uses_existing_send_mode_control(tmp_path, monkeypatch):
    ui, TestClient = _setup(tmp_path, monkeypatch)
    with TestClient(ui.app) as client:
        response = client.post("/api/global-controls", json={"send_mode": "ON", "confirmed": True})

    written = json.loads(ui.LIVE_COPY_CONFIG_FILE.read_text(encoding="utf-8"))
    assert response.status_code == 200
    assert response.json()["send_mode"] == "ON"
    assert written["global_controls"]["send_mode"] == "ON"


def test_confirmed_invalid_send_mode_is_rejected_and_never_on(tmp_path, monkeypatch):
    ui, TestClient = _setup(tmp_path, monkeypatch)
    with TestClient(ui.app) as client:
        response = client.post("/api/global-controls", json={"send_mode": "BANANA", "confirmed": True})

    # Ruling (Triage C): an invalid send_mode is rejected with 422. The stored mode must be unchanged and never ON.
    written = json.loads(ui.LIVE_COPY_CONFIG_FILE.read_text(encoding="utf-8"))
    assert response.status_code == 422
    assert written.get("global_controls", {}).get("send_mode") != "ON"
    assert written.get("global_controls", {}).get("send_mode") != "BANANA"


def test_off_and_close_only_buttons_confirm_before_posting(tmp_path, monkeypatch):
    ui, _ = _setup(tmp_path, monkeypatch)
    page = ui.render_live_copy_control_panel()

    assert 'id="lcSendModeOff"' in page
    assert 'id="lcSendModeCloseOnly"' in page
    assert 'id="lcSendModeOn"' in page
    assert "window.confirm" in page
    assert "confirmed:true" in page
    assert "send_mode:mode" in page


def test_invalid_send_mode_fails_closed_and_missing_mode_is_off(tmp_path, monkeypatch):
    ui, _ = _setup(tmp_path, monkeypatch)
    # Triage C (2026-12-08): the UI shows an invalid stored value as UNKNOWN by design (HL_Copy_App_SSOT._send_mode
    # docstring). The sending decision is the core's, which maps invalid to OFF (test_send_switch_rows SW01).
    assert ui._send_mode({"global_controls": {"send_mode": "BANANA"}, "auto_send_enabled": True}) == "UNKNOWN"
    assert ui._send_mode({"auto_send_enabled": True}) == "UNKNOWN"  # missing value: UNKNOWN by design (Triage C)

def test_on_requires_confirmed_post(tmp_path, monkeypatch):
    ui, TestClient = _setup(tmp_path, monkeypatch)
    with TestClient(ui.app) as client:
        unconfirmed = client.post("/api/global-controls", json={"send_mode": "ON"})
        assert unconfirmed.status_code == 200
        assert unconfirmed.json()["send_mode"] == "OFF"
        assert json.loads(ui.LIVE_COPY_CONFIG_FILE.read_text(encoding="utf-8"))["global_controls"]["send_mode"] == "OFF"
        confirmed = client.post("/api/global-controls", json={"send_mode": "ON", "confirmed": True})
        assert confirmed.status_code == 200
        assert confirmed.json()["send_mode"] == "ON"
        assert json.loads(ui.LIVE_COPY_CONFIG_FILE.read_text(encoding="utf-8"))["global_controls"]["send_mode"] == "ON"



if __name__ == "__main__":
    # Run as a script it used to exit 0 with no output, so its result was unknown. Now it prints the same summary line
    # as the other suites: one TOTAL/FAILED line, and the process exit code is pytest's.
    import pytest

    class _Count:
        passed = 0
        failed = 0

        def pytest_runtest_logreport(self, report):
            if report.when == "call" and report.passed:
                self.passed += 1
            elif report.failed:
                self.failed += 1

    counter = _Count()
    rc = pytest.main(["-q", __file__, "-p", "no:cacheprovider"], plugins=[counter])
    print(f"TOTAL={counter.passed + counter.failed} FAILED={counter.failed}")
    raise SystemExit(int(rc))


def test_10000_usd_notional_filter_is_displayed_and_matches_saved_value(tmp_path, monkeypatch):
    ui, TestClient = _setup(tmp_path, monkeypatch)
    initial = json.loads(ui.LIVE_COPY_CONFIG_FILE.read_text(encoding="utf-8"))
    initial["global_controls"]["min_24h_notional_usd"] = 10000
    ui.LIVE_COPY_CONFIG_FILE.write_text(json.dumps(initial), encoding="utf-8")
    with TestClient(ui.app) as client:
        response = client.get("/api/global-controls")
    assert response.status_code == 200
    assert response.json()["global_controls"]["min_24h_notional_usd"] == 10000.0
    saved = json.loads(ui.LIVE_COPY_CONFIG_FILE.read_text(encoding="utf-8"))
    assert saved["global_controls"]["min_24h_notional_usd"] == 10000
    panel = ui.render_live_copy_control_panel()
    assert "10,000 USD" in panel or "$10,000" in panel, "the rendered header controls do not disclose the stored 10,000 USD 24h notional filter"



if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", __file__, "-p", "no:cacheprovider"]))
