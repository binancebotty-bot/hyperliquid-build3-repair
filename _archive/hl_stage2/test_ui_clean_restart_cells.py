#!/usr/bin/env python3
"""Rendered front-page cell guards for empty/restarted engine state."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import HL_Copy_App_SSOT as ui


def test_home_renders_activity_counts_from_model_rows():
    ui.get_model_state_cached = lambda max_age_sec=5.0: {}
    page = ui.render_home({
        "wallet_rows": [{"wallet": "0x" + "a" * 40, "fill_count": 7,
                         "exit_count": 3, "open_position_count": 2,
                         "include_in_portfolio": True}],
    })
    assert '<span>FILLS</span><b class="' in page and '>7</b>' in page
    assert '<span>EXITS</span><b class="' in page and '>3</b>' in page
    assert '<span>OPEN POS</span><b class="' in page and '>2</b>' in page


def test_home_empty_restart_renders_zero_activity_counts():
    ui.get_model_state_cached = lambda max_age_sec=5.0: {}
    page = ui.render_home({})
    assert '<span>FILLS</span><b class="' in page and '>0</b>' in page
    assert '<span>EXITS</span><b class="' in page and '>0</b>' in page
    assert '<span>OPEN POS</span><b class="' in page and '>0</b>' in page


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-q"]))
