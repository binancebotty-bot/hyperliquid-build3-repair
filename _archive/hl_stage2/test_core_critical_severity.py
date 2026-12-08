import os
from pathlib import Path

os.environ["HL_LIVE_ENV_FILE"] = str(Path(__file__).with_name("no-env-file"))

import HL_Live_Copy_Service_Core as core


def test_critical_severity_overrides_manual_review_and_recovery_states():
    assert core.classify_integrity_severity("MANUAL_REVIEW", "CRITICAL") == "RED"
    assert core.classify_integrity_severity("EXIT_RECOVERY_REQUIRED", "CRITICAL") == "RED"
