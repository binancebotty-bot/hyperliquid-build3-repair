"""Make the standalone close regression script visible to pytest."""
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUITE = Path(os.environ.get("CLOSE_RUNNER_TARGET", HERE / "test_close_unproven_start_send_off.py")).resolve()


def test_standalone_suite_passes():
    result = subprocess.run([sys.executable, str(SUITE)], cwd=HERE, capture_output=True, text=True)
    output = result.stdout + result.stderr
    assert result.returncode == 0, f"suite exit={result.returncode}\n{output}"
    assert not re.search(r"(?m)^.*\bFAIL\b.*$", output), output
    totals = re.findall(r"(?m)^TOTAL=\d+ FAILED=(\d+)\s*$", output)
    if totals:
        assert "0" in totals, output
    else:
        lines = [line for line in output.splitlines() if line.strip()]
        assert lines and all(re.fullmatch(r"RESULT::\S+_PASS", line) for line in lines), output
