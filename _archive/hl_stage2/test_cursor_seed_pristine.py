"""Fix 2a: leader cursors are seeded at NOW on a pristine zero and NEVER on a restart."""
import importlib.util
import json
import os
import sys
import tempfile

CORE_DIR = os.environ.get("HL_TEST_CORE_DIR", os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CORE_DIR)


def load_core():
    path = os.path.join(CORE_DIR, "HL_Live_Copy_Service_Core.py")
    spec = importlib.util.spec_from_file_location("hl_core_seed_test", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["hl_core_seed_test"] = mod
    spec.loader.exec_module(mod)
    return mod


core = load_core()


class FakeCfg:
    config_path = None

    def __init__(self, wallets):
        self._w = wallets

    def wallets(self):
        return {w: {} for w in self._w}

    def wallet_enabled(self, w):
        return True

    def wallet_mode(self, w):
        return "LIVE"


class FakeDedupe:
    def __init__(self):
        self.times = {}

    def set_enable_times(self, times):
        self.times = dict(times)


NOW = 1796900000000
WALLETS = ["0xaaa", "0xbbb", "0xccc"]


def test_pristine_zero_seeds_every_enabled_cursor_at_now():
    """No state file at all = pristine zero: every enabled leader is anchored at now."""
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "clean_core_runtime_state.json")
        d = FakeDedupe()
        out = core.seed_leader_cursors_if_pristine(FakeCfg(WALLETS), d, state_path=path, now_ms=NOW)
        assert out == {w: NOW for w in WALLETS}, f"cursors not seeded at now: {out}"
        saved = json.load(open(path, encoding="utf-8"))
        assert saved["last_leader_poll_cursor_ms"] == {w: NOW for w in WALLETS}
        assert saved["cursor_seed_reason"] == "PRISTINE_ZERO_NO_CURSOR"
        assert d.times == {w: NOW for w in WALLETS}, "enable times were not set, so pre_enable still uses the stale anchor"


def test_restart_never_reseeds_and_keeps_durable_cursors():
    """A state file with cursors = restart or crash recovery: replay any age from the saved cursor."""
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "clean_core_runtime_state.json")
        before = {"last_leader_poll_cursor_ms": {"0xaaa": 111, "0xbbb": 222}}
        json.dump(before, open(path, "w", encoding="utf-8"))
        raw_before = open(path, "rb").read()
        d = FakeDedupe()
        out = core.seed_leader_cursors_if_pristine(FakeCfg(WALLETS), d, state_path=path, now_ms=NOW)
        assert out == {}, f"a restart must never reseed, got {out}"
        assert open(path, "rb").read() == raw_before, "restart reseeding rewrote the cursor file"
        assert d.times == {}, "restart must not overwrite enable times"


def test_single_existing_cursor_blocks_seeding():
    """Partial cursors still count as NOT pristine - never seed on top of a recovery."""
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "clean_core_runtime_state.json")
        json.dump({"last_leader_poll_cursor_ms": {"0xaaa": 5}}, open(path, "w", encoding="utf-8"))
        out = core.seed_leader_cursors_if_pristine(FakeCfg(WALLETS), FakeDedupe(), state_path=path, now_ms=NOW)
        assert out == {}, f"seeded despite an existing cursor: {out}"


def test_no_enabled_wallets_seeds_nothing():
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "clean_core_runtime_state.json")
        assert core.seed_leader_cursors_if_pristine(FakeCfg([]), FakeDedupe(), state_path=path, now_ms=NOW) == {}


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
