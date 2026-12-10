"""D4 — config must persist outside the state (audit) folder.

Red on the base head: LIVE_CONFIG_FILE is AUDIT_DIR/live_config.json, so the
settings file dies with the state folder and there is no environment override.

Run alone:  python -m pytest test_d4_config_outside_state_red.py -q -p no:cacheprovider
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable


def probe(extra_env=None, audit=None):
    """Import the Core in a clean subprocess; return (config_path, audit_dir)."""
    tmp = Path(tempfile.mkdtemp(prefix="d4probe_"))
    state = Path(audit) if audit else (tmp / "state")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    env.pop("HL_LIVE_CONFIG_FILE", None)
    env.update({
        "HL_LIVE_AUDIT_DIR": str(state),
        "HL_LIVE_ENV_FILE": "/nonexistent",
        "HL_LIVE_WS_ENABLED": "0",
        "HL_LIVE_HL_PRIVATE_KEY": "0x" + "1" * 64,
        "HL_LEADER_NETWORK": "testnet",
        "HL_FOLLOWER_NETWORK": "testnet",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
    })
    if extra_env:
        env.update(extra_env)
    code = (
        "import json, HL_Live_Copy_Service_Core as c;"
        "print(json.dumps({'config': str(c.LIVE_CONFIG_FILE), 'audit': str(c.AUDIT_DIR)}))"
    )
    # stdin=DEVNULL: the child must not inherit the parent's stdin handle. When the parent has no valid stdin (background
    # jobs, some harnesses) Windows Popen fails with WinError 6 before the Core runs; that was the d4 "flake".
    out = subprocess.run([PY, "-c", code], cwd=str(HERE), env=env, stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stdout + out.stderr
    payload = json.loads(out.stdout.strip().splitlines()[-1])
    return Path(payload["config"]), Path(payload["audit"])


def test_default_config_is_outside_the_state_folder():
    cfg, audit = probe()
    assert audit not in cfg.parents, (
        "REGRESSION: config resolves inside the state folder: %s (AUDIT_DIR=%s)" % (cfg, audit))


def test_env_override_is_honoured():
    tmp = Path(tempfile.mkdtemp(prefix="d4ovr_"))
    want = tmp / "outside" / "live_config.json"
    want.parent.mkdir(parents=True, exist_ok=True)
    cfg, audit = probe({"HL_LIVE_CONFIG_FILE": str(want)})
    assert cfg == want, "HL_LIVE_CONFIG_FILE ignored: resolved %s, wanted %s" % (cfg, want)
    assert audit not in cfg.parents


def test_legacy_config_is_migrated_once_when_new_path_absent():
    tmp = Path(tempfile.mkdtemp(prefix="d4mig_"))
    state = tmp / "state"
    new = tmp / "outside" / "live_config.json"
    state.mkdir(parents=True, exist_ok=True)
    (state / "live_config.json").write_text('{"wallets": {"0xlegacy": {"enabled": true}}}', encoding="utf-8")
    assert not new.exists(), "precondition: new path must be absent"
    cfg, audit = probe({"HL_LIVE_CONFIG_FILE": str(new)}, audit=state)
    assert cfg == new, "resolved %s, wanted %s" % (cfg, new)
    assert new.exists(), "legacy config was not migrated to %s" % new
    assert "0xlegacy" in new.read_text(encoding="utf-8")


def test_migration_never_overwrites_an_existing_config():
    tmp = Path(tempfile.mkdtemp(prefix="d4now_"))
    state = tmp / "state"
    new = tmp / "outside" / "live_config.json"
    state.mkdir(parents=True, exist_ok=True)
    new.parent.mkdir(parents=True, exist_ok=True)
    (state / "live_config.json").write_text('{"marker": "legacy"}', encoding="utf-8")
    new.write_text('{"marker": "current"}', encoding="utf-8")
    probe({"HL_LIVE_CONFIG_FILE": str(new)}, audit=state)
    assert "current" in new.read_text(encoding="utf-8"), "migration overwrote the live config"
