from __future__ import annotations

import sys
import json
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import HL_Copy_App_SSOT as ui
import HL_Live_Copy_Service_Core as engine


@pytest.mark.parametrize(
    "watchdog_state,expected_level",
    [("RED", "red"), ("GREEN", "green")],
)
def test_status_banner_applies_watchdog_health(monkeypatch, watchdog_state, expected_level):
    now = ui.datetime.now(ui.timezone.utc)
    watchdog_status = {
        "state": watchdog_state,
        "alerts": ["test alert"] if watchdog_state == "RED" else [],
        "written_at": now.isoformat(),
    }
    monkeypatch.setattr(ui, "_live_order_intents_path", lambda: HERE / "missing-order-intents.csv")
    monkeypatch.setattr(ui, "_load_manual_live_positions", lambda: {})
    monkeypatch.setattr(ui, "_load_recent_send_attempts", lambda limit=20: [])
    monkeypatch.setattr(ui, "_load_send_attempt_counts", lambda: {})
    monkeypatch.setattr(ui, "_fetch_exchange_account_snapshot", lambda: {
        "available": False, "open_positions": [], "realized_fill_points": [],
    })
    monkeypatch.setattr(ui, "_manual_live_summary", lambda *args: {})
    monkeypatch.setattr(ui, "_follower_account_value_safe", lambda: {"ok": False, "reason": "test"})
    monkeypatch.setattr(ui, "_append_exchange_history", lambda *args: None)
    monkeypatch.setattr(ui, "_load_live_ws_health", lambda: {})
    monkeypatch.setattr(ui, "_load_clean_core_status", lambda: {"service_state": {}})
    monkeypatch.setattr(ui, "_load_live_integrity_status", lambda: {"status": "GREEN", "available": True})
    monkeypatch.setattr(ui, "_load_recent_reconciliation_rows", lambda limit=500: ([], 0))
    monkeypatch.setattr(ui, "_load_live_copy_config", lambda: {"wallets": {}, "global_controls": {"send_mode": "OFF"}})
    monkeypatch.setattr(ui, "_build_live_leader_performance", lambda *args: {})
    monkeypatch.setattr(ui, "_build_account_reconciliation", lambda *args: {})
    monkeypatch.setattr(ui, "_load_recent_live_fills", lambda limit=500: [])
    monkeypatch.setattr(ui, "_build_live_wallet_rows", lambda *args, **kwargs: [])
    monkeypatch.setattr(ui, "_build_real_copy_positions", lambda *args: [])
    monkeypatch.setattr(ui, "_build_execution_quality_rows", lambda *args, **kwargs: [])
    monkeypatch.setattr(ui, "_build_execution_quality_summary", lambda *args: {})
    monkeypatch.setattr(ui, "_build_manual_reconciliation_rows", lambda *args: [])
    monkeypatch.setattr(ui, "_build_recent_send_warning_groups", lambda *args: [])
    monkeypatch.setattr(ui, "_build_live_top_status", lambda *args: {
        "health": {"level": "green", "text": "Healthy"},
        "send_mode": "OFF", "sending": "UNKNOWN", "live_wallets": 0,
        "resting_entry_limits": 0, "effective_real_orders_enabled": None,
        "master_real_orders_enabled": False, "send_block_reason": "",
    })
    monkeypatch.setattr(ui, "_build_pnl_tally", lambda *args: {})
    monkeypatch.setattr(ui, "_engine_alert", lambda: "")
    monkeypatch.setattr(
        ui, "load_json",
        lambda path, default=None: watchdog_status if Path(path).name == "watchdog_status.json" else default,
    )

    banner = ui._live_audit_summary_full()["status_banner"]

    assert banner["health"]["level"] == expected_level
    if watchdog_state == "RED":
        assert banner["health"]["text"] == "Watchdog RED: test alert"


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"global_controls": {}},
        {"global_controls": {"send_mode": "BANANA"}},
    ],
)
def test_missing_or_invalid_send_mode_resolves_unknown_and_is_preserved(config):
    raw_controls = config.get("global_controls", {})
    normalised = ui._normalise_global_controls(raw_controls)
    assert "send_mode" in normalised
    assert normalised["send_mode"] == raw_controls.get("send_mode", "UNKNOWN")
    assert ui._send_mode(config) == "UNKNOWN"


def test_sending_label_uses_explicit_effective_state(monkeypatch):
    monkeypatch.setattr(ui, "_engine_ws_enabled", lambda *args: False)
    monkeypatch.setattr(ui, "_load_resting_withdraw_pending", lambda: {})
    monkeypatch.setattr(ui, "_build_health_summary", lambda *args, **kwargs: {})
    config = {"global_controls": {"send_mode": "ON", "master_real_orders_enabled": True}}
    base_args = (config, {}, {}, {"status": "GREEN", "available": True}, [], [], [])

    assert ui._build_live_top_status(*base_args)["sending"] == "UNKNOWN"
    assert ui._build_live_top_status(*base_args[:2], {"effective_real_orders_enabled": True}, *base_args[3:])["sending"] == "ON"
    assert ui._build_live_top_status(*base_args[:2], {"effective_real_orders_enabled": False}, *base_args[3:])["sending"] == "OFF"


def test_close_only_sending_label_is_preserved_in_python(monkeypatch):
    monkeypatch.setattr(ui, "_engine_ws_enabled", lambda *args: False)
    monkeypatch.setattr(ui, "_load_resting_withdraw_pending", lambda: {})
    monkeypatch.setattr(ui, "_build_health_summary", lambda *args, **kwargs: {})
    status = ui._build_live_top_status(
        {"global_controls": {"send_mode": "CLOSE"}}, {},
        {"effective_real_orders_enabled": True},
        {"status": "GREEN", "available": True}, [], [], [],
    )
    assert status["sending"] == "CLOSE ONLY"


def test_close_only_sending_label_is_preserved_in_page_js():
    page = ui.render_live_copy_control_panel()
    render_banner = page.split("function renderBanner(){", 1)[1].split("async function ackHealth()", 1)[0]
    assert "mode==='CLOSE'?'CLOSE ONLY'" in render_banner
    assert "st.send_mode" in render_banner
    assert "UNKNOWN" in render_banner


def test_invalid_send_mode_is_rejected_without_writing(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    config_path = tmp_path / "live_config.json"
    config_path.write_text(json.dumps({"global_controls": {"send_mode": "ON"}}), encoding="utf-8")
    monkeypatch.setattr(ui, "LIVE_COPY_CONFIG_FILE", config_path)
    writes = []
    monkeypatch.setattr(ui, "_save_live_copy_config", lambda config: writes.append(config))

    with TestClient(ui.app) as client:
        response = client.post("/api/global-controls", json={"send_mode": "BANANA", "confirmed": True})

    assert response.status_code >= 400
    assert response.json()["ok"] is False
    assert writes == []


def test_missing_send_mode_save_preserves_its_absence(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    config_path = tmp_path / "live_config.json"
    config_path.write_text(json.dumps({"global_controls": {"max_order_notional_usd": 300}}), encoding="utf-8")
    monkeypatch.setattr(ui, "LIVE_COPY_CONFIG_FILE", config_path)
    writes = []
    monkeypatch.setattr(ui, "_save_live_copy_config", lambda config: writes.append(config))

    with TestClient(ui.app) as client:
        response = client.post("/api/global-controls", json={"max_order_notional_usd": 400})

    assert response.status_code == 200
    assert len(writes) == 1
    assert "send_mode" not in writes[0]["global_controls"]


@pytest.mark.parametrize(
    "config",
    [
        {"global_controls": {"send_mode": "UNKNOWN"}},
        {"global_controls": {"send_mode": "on"}},
        {"global_controls": {"send_mode": "close only"}},
        {"global_controls": {"send_mode": ""}},
        {"global_controls": {}},
        {},
    ],
    ids=["unknown", "lowercase-on", "lowercase-close-only", "empty", "missing-mode", "missing-controls"],
)
def test_engine_sending_gate_fails_closed_for_unrecognised_or_missing_mode(tmp_path, monkeypatch, config):
    monkeypatch.setenv("HL_LIVE_AUTO_SEND_ENABLED", "1")
    config_path = tmp_path / "live_config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    manager = engine.ConfigManager(config_path=config_path)
    assert manager.send_mode_now() == "OFF", config
    assert manager.master_switch_now() is False, config


def test_builder_dex_list_unavailable_has_plain_banner_text(monkeypatch):
    now_ms = int(ui.time.time() * 1000)
    health = ui._build_health_summary(
        {"entry_sends_blocked_reason": "BUILDER_DEX_LIST_UNAVAILABLE", "last_state_write_ms": now_ms},
        {"status": "GREEN", "available": True},
        now_ms=now_ms,
    )
    assert health["text"] == "Stopped: new entries paused because the builder DEX list could not be loaded (exits still run)"


def test_send_mode_buttons_remain_in_served_html():
    page = ui.render_live_copy_control_panel()
    for button_id in ("lcSendModeOff", "lcSendModeCloseOnly", "lcSendModeOn"):
        assert f'id="{button_id}"' in page


def test_health_and_integrity_routes_remain_registered():
    routes = {route.path for route in ui.app.routes}
    assert "/api/health/acknowledge" in routes
    assert "/api/integrity/rows" in routes
    assert "/api/integrity/clear" in routes

