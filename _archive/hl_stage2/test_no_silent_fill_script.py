"""Runs test_core_no_silent_fill.py under pytest so the silent-fill suite is part of the pytest run."""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def test_no_silent_fill_script_passes():
    proc = subprocess.run([sys.executable, str(HERE / "test_core_no_silent_fill.py")], capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    assert "FAILED=0" in proc.stdout
