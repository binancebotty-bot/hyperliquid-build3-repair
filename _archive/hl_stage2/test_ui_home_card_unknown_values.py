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


def _card(page, title):
    return page.split(f'<div class="label">{title}</div>', 1)[1].split('<div class="card group-card', 1)[0]


def _cell(page, title, label):
    import re
    m = re.search(rf'<span>{re.escape(label)}</span><b class="([^"]*)">([^<]*)</b>', _card(page, title))
    assert m, f"no {label} cell in {title}"
    return m.group(1), m.group(2)


def test_missing_pnl_total_renders_unknown(monkeypatch):
    page = _home(monkeypatch, {"lead": {"realized": None, "unrealized": 0.0}, "copy": {"realized": 0.0, "unrealized": 0.0}})
    assert _cell(page, "PNL", "LEAD")[1] == "UNKNOWN"


def test_true_zero_still_renders_dollar_zero(monkeypatch):
    page = _home(monkeypatch, {"lead": {"realized": 0.0, "unrealized": 0.0}, "copy": {"realized": 0.0, "unrealized": 0.0}})
    assert _cell(page, "REALISED", "LEAD")[1].startswith("$0.00")


def test_missing_win_rate_renders_unknown(monkeypatch):
    page = _home(monkeypatch, {"lead": {}, "copy": {}, "win_rate": None})
    assert _cell(page, "ACTIVITY", "WIN")[1] == "UNKNOWN"


def test_missing_avg_trade_pct_renders_unknown(monkeypatch):
    page = _home(monkeypatch, {"lead": {}, "copy": {}, "avg_trade_pct": None})
    assert _cell(page, "COPYABILITY", "AVG TRADE %")[1] == "UNKNOWN"


def test_missing_required_leverage_renders_unknown(monkeypatch):
    page = _home(monkeypatch, {"lead": {}, "copy": {}, "max_required_leverage": None})
    assert _cell(page, "COPYABILITY", "REQ LEV")[1] == "UNKNOWN"


def test_missing_open_notional_renders_unknown(monkeypatch):
    page = _home(monkeypatch, {"lead": {}, "copy": {}, "open_notional_usd": None})
    assert _cell(page, "EXPOSURE", "OPEN")[1] == "UNKNOWN"


def test_missing_drawdown_renders_unknown_on_home(monkeypatch):
    page = _home(monkeypatch, {"lead": {"realized": 0.0, "unrealized": 0.0}, "copy": {"realized": 0.0, "unrealized": 0.0}})
    assert _cell(page, "DRAWDOWN", "LEAD DD")[1] == "UNKNOWN"
    assert _cell(page, "MAX DD", "LEAD")[1] == "UNKNOWN"
