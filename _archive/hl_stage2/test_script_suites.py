"""Runs each plain-script suite (see conftest.py collect_ignore) as a subprocess and asserts exit code 0."""
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import collect_ignore

HERE = Path(__file__).resolve().parent


@pytest.mark.parametrize("name", collect_ignore)
def test_script_suite_exits_zero(name):
    r = subprocess.run([sys.executable, "-u", str(HERE / name)], capture_output=True, text=True, timeout=900, cwd=str(HERE))
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
