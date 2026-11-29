"""Home summary cards must not invent zero when a PnL value is missing."""
from __future__ import annotations

import HL_Copy_App_SSOT as ui


def _home(monkeypatch, portfolio):
    monkeypatch.setattr(ui, "load_ui_state", lambda: {})
    monkeypatch.setattr(ui, "sorted_rows", lambda _state: [])
    monkeypatch.setattr(ui, "health_status_label", lambda: ("OK", ""))
    monkeypatch.setattr(ui, "_engine_wallet_summary", lambda: (0, 0, "NO ACTIVE WALLETS"))
    monkeypatch.setattr(ui, "validate_render_contract", lambda _state: [])
    monkeypatch.setattr(ui, "render_chart", lambda _history: "")
    return ui.render_home({"portfolio": portfolio})


def test_missing_lead_and_copy_realised_and_unrealised_render_unknown(monkeypatch):
    page = _home(monkeypatch, {
        "lead": {"realized": None, "unrealized": None},
        "copy": {"realized": None, "unrealized": None},
    })
    for title in ("REALISED", "UNREALISED"):
        card = page.split(f'<div class="label">{title}</div>', 1)[1].split(
            '<div class="card group-card', 1
        )[0]
        assert "LEAD" in card and "COPY" in card
        assert "0.00" not in card and "-$0.00" not in card
        assert "—" in card or "UNKNOWN" in card or "-" in card
