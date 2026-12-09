"""Fix 2a (revised after Reviewer B): seed only on positive pristine evidence."""
import importlib.util
import json
import os
import sys
import tempfile

CORE_DIR = os.environ.get("HL_TEST_CORE_DIR", os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CORE_DIR)


def load_core():
    path = os.path.join(CORE_DIR, "HL_Live_Copy_Service_Core.py")
    spec = importlib.util.spec_from_file_location("hl_core_seed2", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["hl_core_seed2"] = mod
    spec.loader.exec_module(mod)
    return mod


core = load_core()
NOW = 1796900000000
WALLETS = ["0xaaa", "0xbbb", "0xccc"]


class FakeCfg:
    def __init__(self, wallets, config_path=None):
        self._w = wallets
        self.config_path = config_path

    def wallets(self):
        return {w: {} for w in self._w}

    def wallet_enabled(self, w):
        return True

    def wallet_mode(self, w):
        return "LIVE"


class FakeDedupe:
    def __init__(self):
        self.times = {}

    def set_enable_times(self, t):
        self.times = dict(t)


def write_state(path, obj):
    json.dump(obj, open(path, "w", encoding="utf-8"))


def test_pristine_zero_seeds_and_marks_the_state():
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "state.json")
        out = core.seed_leader_cursors_if_pristine(FakeCfg(WALLETS), FakeDedupe(), state_path=p, now_ms=NOW)
        assert out == {w: NOW for w in WALLETS}, out
        saved = json.load(open(p, encoding="utf-8"))
        assert saved["cursor_seed_reason"] == "PRISTINE_ZERO_NO_CURSOR"
        assert saved["last_leader_poll_cursor_ms"] == {w: NOW for w in WALLETS}


def test_old_live_start_is_not_pristine():
    """Reviewer B HIGH 1: a state that already has history must never be advanced to now."""
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "state.json")
        write_state(p, {"live_start_ms": NOW - 3600000})
        before = open(p, "rb").read()
        assert core.seed_leader_cursors_if_pristine(FakeCfg(WALLETS), FakeDedupe(), state_path=p, now_ms=NOW) == {}
        assert open(p, "rb").read() == before, "a non-pristine state was rewritten"


def test_processed_history_blocks_seeding():
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "state.json")
        write_state(p, {"live_start_ms": NOW, "processed_leader_fill_ids": ["f1", "f2"]})
        assert core.seed_leader_cursors_if_pristine(FakeCfg(WALLETS), FakeDedupe(), state_path=p, now_ms=NOW) == {}


def test_existing_cursor_blocks_seeding_and_file_is_untouched():
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "state.json")
        write_state(p, {"last_leader_poll_cursor_ms": {"0xaaa": 111}})
        before = open(p, "rb").read()
        assert core.seed_leader_cursors_if_pristine(FakeCfg(WALLETS), FakeDedupe(), state_path=p, now_ms=NOW) == {}
        assert open(p, "rb").read() == before


def test_corrupt_state_is_a_loud_failure_not_a_reseed():
    """Reviewer B HIGH 1: load_json used to swallow corruption to {}. It must fail loudly instead."""
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "state.json")
        open(p, "w", encoding="utf-8").write("{not json")
        before = open(p, "rb").read()
        try:
            core.seed_leader_cursors_if_pristine(FakeCfg(WALLETS), FakeDedupe(), state_path=p, now_ms=NOW)
        except RuntimeError as exc:
            assert "SEED_STATE_UNREADABLE" in str(exc), exc
        else:
            raise AssertionError("a corrupt state file was silently reseeded")
        assert open(p, "rb").read() == before, "a corrupt state file was overwritten"


def test_config_file_is_never_rewritten():
    """Reviewer B HIGH 3: the seed must not touch a config the operator owns."""
    with tempfile.TemporaryDirectory() as td:
        cfg_path = os.path.join(td, "live_config.json")
        json.dump({"global_controls": {"send_mode": "OFF"}, "wallets": {"0xaaa": {}}}, open(cfg_path, "w"))
        before = open(cfg_path, "rb").read()
        st = os.path.join(td, "state.json")
        out = core.seed_leader_cursors_if_pristine(FakeCfg(WALLETS, config_path=cfg_path), FakeDedupe(), state_path=st, now_ms=NOW)
        assert out, "should still seed the cursors"
        assert open(cfg_path, "rb").read() == before, "the seed rewrote live_config.json"
        assert json.load(open(cfg_path))["global_controls"]["send_mode"] == "OFF"


def test_off_wallets_are_not_seeded():
    class Cfg(FakeCfg):
        def wallet_mode(self, w):
            return "OFF" if w == "0xccc" else "LIVE"

    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "state.json")
        out = core.seed_leader_cursors_if_pristine(Cfg(WALLETS), FakeDedupe(), state_path=p, now_ms=NOW)
        assert "0xccc" not in out and len(out) == 2, out


def test_seed_runs_before_any_socket_ingress():
    """Reviewer B HIGH 2: the cutover must be established before WS/hot ingress can admit a fill."""
    src = open(os.path.join(CORE_DIR, "HL_Live_Copy_Service_Core.py"), encoding="utf-8", errors="ignore").read()
    seed_at = src.index("seed_leader_cursors_if_pristine(core.cfg")
    ws_at = src.index("core.ws.start()")
    assert seed_at < ws_at, "the cursor seed runs AFTER the websocket starts: fills can enter under the old anchor"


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
