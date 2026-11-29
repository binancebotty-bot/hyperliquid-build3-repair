"""Clean-restart guards for rendered position and PnL cells."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import HL_Copy_App_SSOT as ui


def _clean_home(monkeypatch):
    monkeypatch.setattr(ui, "load_ui_state", lambda: {})
    monkeypatch.setattr(ui, "get_model_state_cached", lambda max_age_sec=5.0: {})
    monkeypatch.setattr(ui, "_account_card_lines", lambda: ["<div>TESTNET</div>"])
    return ui.render_home({})


def test_clean_restart_renders_zero_pnl_and_position_metrics(monkeypatch):
    page = _clean_home(monkeypatch)
    assert '<span>LEAD</span><b class="zero">$0.00 (+0.00%)</b>' in page
    assert '<span>COPY</span><b class="zero">$0.00 (+0.00%)</b>' in page
    assert '<span>Δ</span><b class="zero">$0.00 (+0.00%)</b>' in page
    assert '<span>LEAD DD</span><b class="zero">$0.00 (-0.00%)</b>' in page
    assert '<span>OPEN</span><b class="zero">$0.00</b>' in page
    assert '<span>MAX</span><b class="zero">$0.00</b>' in page
    assert '<span>OPEN POS</span><b class="zero">0</b>' in page
    assert '<span>FILLS</span><b class="zero">0</b>' in page
    assert '<span>EXITS</span><b class="zero">0</b>' in page


def test_clean_restart_does_not_render_prior_snapshot_values(monkeypatch, tmp_path):
    stale = tmp_path / "portfolio_history.json"
    stale.write_text('[{"copy_pnl":9999,"open_position_count":7}]', encoding="utf-8")
    page = _clean_home(monkeypatch)
    assert "9999" not in page
    assert ">7</b>" not in page
    assert 'class="metric-line"><span>OPEN POS</span><b class="' in page
