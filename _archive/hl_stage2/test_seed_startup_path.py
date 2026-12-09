"""Caller-level proof: main() itself seeds a pristine state dir before anything can trade.

Reviewer B asked for evidence from the actual startup path, not from a helper unit test. The machine-wide engine lock
forbids a real second engine while the soak engine runs, so this stub only the lock and the sender-key probe, and lets
every other startup step run for real on a scratch audit dir.
"""
import importlib.util
import json
import os
import sys
import tempfile

CORE_DIR = os.environ.get("HL_TEST_CORE_DIR", os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CORE_DIR)


def load_core():
    path = os.path.join(CORE_DIR, "HL_Live_Copy_Service_Core.py")
    spec = importlib.util.spec_from_file_location("hl_core_startup", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["hl_core_startup"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_main_seeds_a_pristine_state_dir_end_to_end():
    td = tempfile.mkdtemp()
    for sub in ("append_only", "app_cache", "alerts", "copy_fill_claims"):
        os.makedirs(os.path.join(td, sub), exist_ok=True)
    cfg = {
        "global_controls": {"send_mode": "OFF", "symbol_blocklist": []},
        "wallets": {"0x1111111111111111111111111111111111111111": {"enabled": True, "mode": "LIVE"},
                    "0x2222222222222222222222222222222222222222": {"enabled": True, "mode": "LIVE"}},
    }
    json.dump(cfg, open(os.path.join(td, "live_config.json"), "w", encoding="utf-8"), indent=2)

    os.environ["HL_LIVE_AUDIT_DIR"] = td
    os.environ["HL_LIVE_CONFIG_FILE"] = os.path.join(td, "live_config.json")
    os.environ["HL_LIVE_ENV_FILE"] = "/nonexistent"
    os.environ["HL_LIVE_WS_ENABLED"] = "0"
    os.environ["HL_LEADER_NETWORK"] = "testnet"
    os.environ["HL_FOLLOWER_NETWORK"] = "testnet"

    core = load_core()
    # stub ONLY the machine-wide lock and the key probe; everything else runs for real
    core.acquire_global_instance_lock = lambda *a, **k: None
    core.acquire_instance_lock = lambda *a, **k: None
    core.sender_key_check = lambda: {"ok": None, "detail": "startup test: no key"}

    state_path = os.path.join(td, "clean_core_runtime_state.json")
    assert not os.path.exists(state_path), "precondition: pristine dir has no runtime state"

    argv = sys.argv[:]
    sys.argv = ["HL_Live_Copy_Service_Core.py", "--once"]
    try:
        try:
            core.main()
        except SystemExit as exc:
            if exc.code not in (0, None):
                raise
    finally:
        sys.argv = argv

    assert os.path.exists(state_path), "main() did not write runtime state"
    st = json.load(open(state_path, encoding="utf-8"))
    assert st.get("cursor_seed_reason") == "PRISTINE_ZERO_NO_CURSOR", \
        f"main() did not seed the cursors; state={ {k: st.get(k) for k in ('cursor_seed_reason','last_leader_poll_cursor_ms')} }"
    cursors = st.get("last_leader_poll_cursor_ms") or {}
    assert len(cursors) == 2, f"expected both enabled wallets seeded, got {cursors}"
    assert all(abs(v - st["cursor_seeded_at_ms"]) <= 120000 for v in cursors.values())


if __name__ == "__main__":
    total = failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            total += 1
            try:
                fn()
                print(f"RESULT::{name}_PASS")
            except Exception as exc:
                failed += 1
                print(f"RESULT::{name}_FAIL {type(exc).__name__}: {exc}")
    print(f"TOTAL={total} FAILED={failed}")
    sys.exit(1 if failed else 0)
