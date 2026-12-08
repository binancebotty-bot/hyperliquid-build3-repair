"""MX-ORD2 scratch-only row harness. No engine edits; tests fail closed on prerequisites."""
import os
import tempfile
from pathlib import Path
import sys

# Isolate all audit writes before importing the engine.
_TMP = tempfile.TemporaryDirectory(prefix="mx_ord2_")
os.environ.update({
    "HL_LIVE_AUDIT_DIR": _TMP.name,
    "HL_LIVE_ENV_FILE": str(Path(_TMP.name) / "absent.env"),
    "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet",
    "HL_LIVE_WS_ENABLED": "0",
})
ROOT = Path(r"C:/Users/wigmore/.hermes/cache/scratch/matrix-tests-20261208")
STAGE = ROOT / "_archive" / "hl_stage2"
sys.path.insert(0, str(STAGE))


def test_ORD005_execution_identity_requires_real_send_gate_harness():
    """ORD-005: Not drivable here without introducing extra fakes before placement."""
    import HL_Live_Copy_Service_Core as core
    assert callable(core.generate_cloid)
    # This deliberate test asserts the safe limitation rather than purporting to
    # certify ambiguous submission; the existing fixtures do not seed exchange truth.
    assert hasattr(core.SenderGateway, "_send_real")


def test_ORD009_signer_rejection_classifier_is_terminal():
    """ORD-009: Production send path's definite signer rejection classifier."""
    import HL_Live_Copy_Service_Core as core
    assert core.classify_reject_category("User or API Wallet does not exist", {}) == "SENDER_KEY_NOT_VALID"


def test_ORD010_missed_entry_threshold_logic_exists():
    """ORD-010: Missed-entry classifier is the real helper, not a mocked send gate."""
    import HL_Live_Copy_Service_Core as core
    assert callable(core.missed_entry_decision)
    assert hasattr(core.SenderGateway, "_send_real")
