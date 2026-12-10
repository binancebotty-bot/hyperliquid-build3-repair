"""Reviewer A regressions for release gates and cross-process claims."""
from __future__ import annotations

import ctypes
import errno
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

_test_env = {
    "HL_LIVE_AUDIT_DIR": tempfile.mkdtemp(prefix="review_a_release_"),
    "HL_LIVE_ENV_FILE": "/nonexistent",
    "HL_LIVE_WS_ENABLED": "0",
    "HL_LIVE_LIQ_PARITY": "0",
    "HL_LEADER_NETWORK": "testnet",
    "HL_FOLLOWER_NETWORK": "testnet",
}
AUDIT_DIR = Path(_test_env["HL_LIVE_AUDIT_DIR"])
_old_env = {key: os.environ.get(key) for key in _test_env}
os.environ.update(_test_env)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import HL_Live_Copy_Service_Core as c  # noqa: E402
for _key, _value in _old_env.items():
    if _value is None:
        os.environ.pop(_key, None)
    else:
        os.environ[_key] = _value

# Release-gate fixtures write config; keep that write inside this test's audit sandbox.
c.LIVE_CONFIG_FILE = AUDIT_DIR / "review_live_config.json"

WALLET, COIN, MID, PARKED, NOW = "0x06ee56c1682ee8a6b504a0ebef23ec27766449e0", "ARB", 0.10628, 83.82043065, 1796800000000
RELEASE_MARKER = c.PENDING_CLOSE_FILE.with_name("pending_close_released.json")


class ValidAccount:
    @staticmethod
    def from_key(key):
        return object()


class FakeExchange:
    def __init__(self, account, **kwargs):
        self.session = None
        self.info = None


class InvalidAccount:
    @staticmethod
    def from_key(key):
        raise ValueError("invalid private key")


class RecordingOrder:
    def __init__(self):
        self.orders = []

    def __call__(self, exchange, coin, is_buy, size, price, tif, reduce_only, *args, **kwargs):
        self.orders.append((coin, size))
        return {"status": "ok", "response": {"data": {"statuses": [{"filled": {
            "oid": f"mock-{len(self.orders)}", "totalSz": str(size), "avgPx": str(price)}}]}}}


def make_gateway():
    c.atomic_write_json(c.LIVE_CONFIG_FILE, {"auto_send_enabled": True, "global_controls": {"send_mode": "ON"},
                                             "wallets": {WALLET: {"enabled": True, "mode": "ON"}}})
    ledger = c.ManualLedger(path=AUDIT_DIR / f"ledger-{time.time_ns()}.json")
    gateway = c.SenderGateway(c.ConfigManager(), c.AuditLogWriter(), ledger)
    ledger.coin_net = lambda coin: -118.6
    ledger.sleeve = lambda wallet, coin: {"signed_size": -118.6}
    gateway._manual_sleeves_for_coin = lambda coin: [(WALLET, {"signed_size": -118.6})]
    c.atomic_write_json(c.EXCHANGE_ACCOUNT_SNAPSHOT_FILE, {"positions_by_coin": {COIN: {"signed_size": -118.6}}})
    c.atomic_write_json(c.ASSET_UNIVERSE_SNAPSHOT_FILE, {"symbols": {COIN: {
        "canonical_coin": COIN, "sdk_coin": COIN, "szDecimals": 4, "price_max_decimals": 5,
        "tradable_by_sender": True}}})
    gateway._asset_snapshot_loaded = False
    gateway._load_asset_universe_snapshot()
    gateway._ensure_margin_mode = lambda *args, **kwargs: None
    gateway.sender_key_invalid = False
    gateway.cfg.send_mode_now = lambda: "ON"
    gateway.cfg.master_switch_now = lambda: True
    gateway.pending_close.clear_all()
    gateway.pending_close.add(WALLET, COIN, "BUY", PARKED, NOW)
    c.follower_mid = lambda coin: MID
    return gateway


# Harness (12-10): holds and releases need FILL-PROVEN ownership (merged rule 0e189829). This fixture has no fills file;
# prove ownership as the leader sleeve, which is what the recorded fills proved.
c.SenderGateway._fill_proven_owned_strict = lambda self, intent: abs(fnum_sleeve(self, intent))
def fnum_sleeve(self, intent):
    try:
        return float(self.ledger.sleeve(intent.fill.leader_wallet, intent.fill.coin).get("signed_size", 0.0) or 0.0)
    except Exception:
        return 0.0


def assert_release_refusal_then_repair(monkeypatch, reason, *, key, account, exchange):
    RELEASE_MARKER.unlink(missing_ok=True)
    gateway = make_gateway()
    order = RecordingOrder()
    gateway._place_order = order
    real_send = gateway._send_real
    send_results = []

    def capture_real_send(intent, timing=None):
        result = real_send(intent, timing)
        send_results.append(result)
        return result

    gateway._send_real = capture_real_send
    monkeypatch.setenv("HL_LIVE_HL_PRIVATE_KEY", key)
    monkeypatch.setattr(c, "HLAccount", account)
    monkeypatch.setattr(c, "HLExchange", exchange)

    refused = gateway.release_parked_min_notional_closes(mid_fn=lambda coin: MID, now_ms=NOW)
    assert refused == [(f"{WALLET}|{COIN}", "REAL_SENDER_NOT_CONFIGURED")]
    assert send_results[-1][2]["status"] == reason
    assert order.orders == []
    assert gateway.pending_close.balance(WALLET, COIN) == pytest.approx(PARKED)
    assert c.load_json(RELEASE_MARKER, {}) == {}

    monkeypatch.setenv("HL_LIVE_HL_PRIVATE_KEY", "mock-testnet-key")
    monkeypatch.setattr(c, "HLAccount", ValidAccount)
    monkeypatch.setattr(c, "HLExchange", FakeExchange)
    repaired = gateway.release_parked_min_notional_closes(mid_fn=lambda coin: MID, now_ms=NOW + 1)
    assert repaired == [(f"{WALLET}|{COIN}", "ORDER_FILLED")]
    assert send_results[-1][:2] == (True, "ORDER_FILLED")
    assert len(order.orders) == 1
    assert gateway.pending_close.balance(WALLET, COIN) == pytest.approx(0)
    assert len(c.load_json(RELEASE_MARKER, {})) == 1


def test_release_real_gate_missing_credentials_then_repair(monkeypatch):
    assert_release_refusal_then_repair(monkeypatch, "CREDENTIALS_MISSING", key="", account=ValidAccount, exchange=FakeExchange)


def test_release_real_gate_sdk_unavailable_then_repair(monkeypatch):
    assert_release_refusal_then_repair(monkeypatch, "SDK_UNAVAILABLE", key="mock-testnet-key", account=ValidAccount, exchange=None)


def test_release_real_gate_invalid_credentials_then_repair(monkeypatch):
    assert_release_refusal_then_repair(monkeypatch, "CREDENTIALS_INVALID", key="mock-testnet-key", account=InvalidAccount, exchange=FakeExchange)


def test_sender_not_configured_refusal_is_kept_separate(monkeypatch):
    gateway = make_gateway()
    gateway._place_order = RecordingOrder()
    monkeypatch.delenv("HL_LIVE_HL_PRIVATE_KEY", raising=False)
    monkeypatch.setattr(c, "HLAccount", ValidAccount)
    monkeypatch.setattr(c, "HLExchange", FakeExchange)
    intent = gateway._release_intent(WALLET, COIN, "BUY", PARKED, MID, NOW)
    ok, reason = gateway.send_if_allowed(intent)
    assert (ok, reason) == (False, "REAL_SENDER_NOT_CONFIGURED")
    assert gateway._place_order.orders == []


def test_unexpected_os_kill_error_holds_claim(monkeypatch):
    monkeypatch.setattr(c.os, "name", "posix")

    def inaccessible(pid, signal):
        raise OSError(errno.EIO, "process query failed")

    monkeypatch.setattr(c.os, "kill", inaccessible)
    assert c._pid_alive(987654321)


def test_liveness_probe_failure_never_reclaims_existing_claim(monkeypatch, tmp_path):
    monkeypatch.setattr(c, "AUDIT_DIR", tmp_path)
    marker_dir = tmp_path / "copy_fill_claims"
    marker_dir.mkdir()
    marker = marker_dir / "uncertain-liveness.claim"
    marker.write_text("copy_fill_id=uncertain-liveness\npid=42424242\n", encoding="utf-8")
    errors = []

    def unknown_liveness(pid):
        raise OSError("process status unavailable")

    monkeypatch.setattr(c, "_pid_alive", unknown_liveness)
    monkeypatch.setattr(c, "log_error", lambda label, error: errors.append((label, error)))
    assert not c.claim_copy_fill_process_marker("uncertain-liveness")
    assert marker.exists()
    assert errors


def _claim_retry_matcher(tmp_path, monkeypatch):
    monkeypatch.setattr(c, "AUDIT_DIR", tmp_path)
    dedupe = c.DedupeStore({}, state_dir=tmp_path / "dedupe")
    assert dedupe.accept_copy("retry-fill")
    matcher = object.__new__(c.CopyFillMatcher)
    matcher.copy_fill_id = lambda raw: raw["id"]
    matcher.on_complete = dedupe.confirm_copy
    matcher.on_retry = dedupe.release_copy
    matcher.ledger = SimpleNamespace(has_applied_copy_fill=lambda _copy_id: False)
    matcher.audit = SimpleNamespace(append_live_fill=lambda _row: None,
                                    append_reconciliation=lambda *_args, **_kwargs: None)
    matcher.matched_intent_ids = set()
    matcher.matched_copy_fill_ids = set()
    matcher.matched_exchange_hashes = set()
    matcher.sent_oid_index = {}
    matcher._choose_intent = lambda _fill, _intents: SimpleNamespace(
        intent_id="intent-1", fill=SimpleNamespace(leader_wallet="0xabc", leader_fill_id="leader-1",
                                                     coin="ETH", price=100),
        sleeve_id="sleeve-1", position_id="position-1", copy_side="BUY", copy_size=1,
        copy_notional=100)
    matcher._book_copy_fill = lambda _intent, fill: (
        booked.append(fill["copy_fill_id"]) or {
            "copy_fill_id": fill["copy_fill_id"], "ledger_action": "APPLIED",
            "wallet_position_before": 0, "wallet_position_after": 1, "coin_net_after": 1})
    matcher._exchange_oid_for_intent_match = lambda _fill, _intent: "test-oid"
    monkeypatch.setattr(c, "leader_timing_columns", lambda *_args: {})
    booked = []
    return matcher, dedupe, booked


def test_claim_storage_failure_releases_copy_dedupe_for_one_booking(monkeypatch, tmp_path):
    matcher, dedupe, booked = _claim_retry_matcher(tmp_path, monkeypatch)
    real_open = c.os.open
    failed = False

    def fail_first_claim(path, flags, *args, **kwargs):
        nonlocal failed
        if not failed and str(path).endswith("retry-fill.claim"):
            failed = True
            raise OSError(errno.EIO, "transient claim storage failure")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(c.os, "open", fail_first_claim)
    assert not matcher.match_and_apply({"id": "retry-fill"}, {})
    assert booked == []
    assert "retry-fill" not in dedupe.processed_copy
    assert "retry-fill" not in dedupe._pending_copy
    assert dedupe.accept_copy("retry-fill")
    assert matcher.match_and_apply({"id": "retry-fill"}, {})
    assert booked == ["retry-fill"]
    assert not dedupe.accept_copy("retry-fill")


def test_uncertain_live_claim_releases_copy_dedupe_then_recovers_once(monkeypatch, tmp_path):
    matcher, dedupe, booked = _claim_retry_matcher(tmp_path, monkeypatch)
    marker_dir = tmp_path / "copy_fill_claims"
    marker_dir.mkdir()
    marker = marker_dir / "retry-fill.claim"
    marker.write_text("copy_fill_id=retry-fill\npid=42424242\n", encoding="utf-8")
    liveness = iter((True, False))
    monkeypatch.setattr(c, "_pid_alive", lambda _pid: next(liveness))

    assert not matcher.match_and_apply({"id": "retry-fill"}, {})
    assert marker.exists()
    assert booked == []
    assert dedupe.accept_copy("retry-fill")
    assert matcher.match_and_apply({"id": "retry-fill"}, {})
    assert booked == ["retry-fill"]
    assert not dedupe.accept_copy("retry-fill")


def test_completed_duplicate_claim_remains_suppressed(monkeypatch, tmp_path):
    matcher, dedupe, booked = _claim_retry_matcher(tmp_path, monkeypatch)
    assert c.claim_copy_fill_process_marker("retry-fill")
    c.commit_copy_fill_process_marker("retry-fill")
    c._INFLIGHT_CLAIMS.discard("retry-fill")

    assert not matcher.match_and_apply({"id": "retry-fill"}, {})
    assert booked == []
    assert not dedupe.accept_copy("retry-fill")


@pytest.mark.skipif(os.name != "nt", reason="Windows process handle semantics")
def test_windows_child_claim_lifecycle_and_handle_cleanup(monkeypatch):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1.5)"],
                             creationflags=subprocess.CREATE_NO_WINDOW,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert c._pid_alive(os.getpid())  # parent stays alive through the child lifecycle
        assert c._pid_alive(child.pid)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.GetProcessHandleCount.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong))
        kernel.GetProcessHandleCount.restype = ctypes.c_int
        count = ctypes.c_ulong()
        kernel.GetProcessHandleCount(kernel.GetCurrentProcess(), ctypes.byref(count))
        before = count.value
        assert c._pid_alive(child.pid)
        kernel.GetProcessHandleCount(kernel.GetCurrentProcess(), ctypes.byref(count))
        assert count.value == before

        marker_dir = AUDIT_DIR / "copy_fill_claims"
        marker_dir.mkdir(parents=True, exist_ok=True)
        marker = marker_dir / "review-live-child.claim"
        marker.write_text(f"copy_fill_id=review-live-child\npid={child.pid}\n", encoding="utf-8")
        assert not c.claim_copy_fill_process_marker("review-live-child")
        assert marker.exists()
        child.wait(timeout=10)  # child exits naturally; never terminate the engine or child
        assert not c._pid_alive(child.pid)
        assert c.claim_copy_fill_process_marker("review-live-child")
        c.commit_copy_fill_process_marker("review-live-child")
        assert not c.claim_copy_fill_process_marker("review-live-child")
        assert c._pid_alive(os.getpid())

        exit_259 = subprocess.Popen([sys.executable, "-c", "raise SystemExit(259)"],
                                    creationflags=subprocess.CREATE_NO_WINDOW,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        assert exit_259.wait(timeout=10) == 259
        assert not c._pid_alive(exit_259.pid)
        marker_259 = marker_dir / "review-exit-259.claim"
        marker_259.write_text(f"copy_fill_id=review-exit-259\npid={exit_259.pid}\n", encoding="utf-8")
        assert c.claim_copy_fill_process_marker("review-exit-259")
        c.commit_copy_fill_process_marker("review-exit-259")
        assert not c.claim_copy_fill_process_marker("review-exit-259")
    finally:
        if child.poll() is None:
            child.wait(timeout=10)


@pytest.mark.skipif(os.name != "nt", reason="Windows OpenProcess error semantics")
@pytest.mark.parametrize(("winerr", "logged"), [(5, False), (6, True)])
def test_windows_open_process_errors_do_not_steal_claim(monkeypatch, tmp_path, winerr, logged):
    import ctypes as ctypes_module

    class Fn:
        def __init__(self, result):
            self.result = result
            self.argtypes = None
            self.restype = None

        def __call__(self, *args):
            return self.result

    class Kernel:
        def __init__(self):
            self.OpenProcess = Fn(0)
            self.GetExitCodeProcess = Fn(0)
            self.CloseHandle = Fn(1)
            self.WaitForSingleObject = Fn(0)

    kernel = Kernel()
    monkeypatch.setattr(ctypes_module, "WinDLL", lambda *args, **kwargs: kernel)
    monkeypatch.setattr(ctypes_module, "get_last_error", lambda: winerr)
    errors = []
    monkeypatch.setattr(c, "log_error", lambda label, error: errors.append((label, error)))
    marker = tmp_path / "access-denied.claim"
    marker.write_text("copy_fill_id=access-denied\npid=42424242\n", encoding="utf-8")
    monkeypatch.setattr(c, "AUDIT_DIR", tmp_path)
    assert not c._stale_claim_released(marker, "access-denied", None)
    assert marker.exists()
    assert bool(errors) is logged


@pytest.mark.skipif(os.name != "nt", reason="Windows wait error semantics")
def test_windows_wait_failure_holds_claim_and_closes_handle(monkeypatch):
    import ctypes as ctypes_module

    class Fn:
        def __init__(self, result):
            self.result = result
            self.argtypes = None
            self.restype = None
            self.calls = 0

        def __call__(self, *args):
            self.calls += 1
            return self.result

    class Kernel:
        def __init__(self):
            self.OpenProcess = Fn(123)
            self.WaitForSingleObject = Fn(0xFFFFFFFF)
            self.CloseHandle = Fn(1)

    kernel = Kernel()
    monkeypatch.setattr(ctypes_module, "WinDLL", lambda *args, **kwargs: kernel)
    monkeypatch.setattr(ctypes_module, "get_last_error", lambda: 6)
    errors = []
    monkeypatch.setattr(c, "log_error", lambda label, error: errors.append((label, error)))
    assert c._pid_alive(42424242)
    assert kernel.CloseHandle.calls == 1
    assert errors and errors[0][0] == "pid_liveness_unknown"


@pytest.mark.skipif(os.name != "nt", reason="Windows API error semantics")
def test_windows_api_exception_holds_claim_and_logs(monkeypatch, tmp_path):
    import ctypes as ctypes_module

    def unavailable(*args, **kwargs):
        raise OSError(6, "Windows process API unavailable")

    monkeypatch.setattr(ctypes_module, "WinDLL", unavailable)
    errors = []
    monkeypatch.setattr(c, "log_error", lambda label, error: errors.append((label, error)))
    marker = tmp_path / "unknown-api.claim"
    marker.write_text("copy_fill_id=unknown-api\npid=42424242\n", encoding="utf-8")
    assert not c._stale_claim_released(marker, "unknown-api", None)
    assert marker.exists()
    assert errors and errors[0][0] == "pid_liveness_unknown"


class ClaimAudit:
    def append_live_fill(self, row):
        pass

    def append_reconciliation(self, *args, **kwargs):
        pass


def make_claim_world(monkeypatch, tmp_path, copy_id):
    monkeypatch.setattr(c, "AUDIT_DIR", tmp_path)
    for name in ("LIVE_FILLS_CSV", "ORDER_INTENTS_CSV", "SEND_ATTEMPTS_CSV", "RECONCILIATION_CSV"):
        monkeypatch.setattr(c, name, tmp_path / (name.lower() + ".csv"))
    ledger = c.ManualLedger(path=tmp_path / "ledger.json")
    matcher = c.CopyFillMatcher(ledger, ClaimAudit())
    dedupe = c.DedupeStore()
    matcher.on_complete = dedupe.confirm_copy
    matcher.on_retry = getattr(dedupe, "release_copy", lambda fill_id: (
        dedupe.processed_copy.discard(fill_id), dedupe._pending_copy.discard(fill_id)))
    fill = c.LeaderFill("leader-fill", WALLET, "BTC", "BUY", 100.0, 1.0, NOW, "TEST", 0, {})
    intent = c.Intent("intent-1", fill, "BUY", 1.0, 100.0, "ON", "fixed", "ENTRY_ALLOWED", "ENTRY",
                      ledger.sleeve_id(WALLET, "BTC"), "", "FLAT", 0.0, 0.0, False, False)
    copy_fill = {"hash": copy_id, "tid": 1, "intent_id": "intent-1", "coin": "BTC", "side": "BUY",
                 "price": 100.0, "size": 0.25,
                 "timestamp_ms": c.utc_now_ms() - c.POLL_OVERLAP_MS - 60_000}
    dedupe.copy_account_baseline_set = True
    core = c.LiveCopyCore.__new__(c.LiveCopyCore)
    core.ledger = ledger
    core.audit = matcher.audit
    core.dedupe = dedupe
    core.matcher = matcher
    core.intents_by_id = {intent.intent_id: intent}
    core._copy_poll_windows = []

    def poll_copy_account_fills(_wallet, start_ms, end_ms, **_kwargs):
        core._copy_poll_windows.append((start_ms, end_ms))
        fills = [copy_fill] if start_ms <= copy_fill["timestamp_ms"] <= end_ms else []
        return fills, "COPY_ACCOUNT_POLLED"

    core.copy_ingestor = SimpleNamespace(poll_copy_account_fills=poll_copy_account_fills)
    core.reconciler = SimpleNamespace(fetch_snapshot=lambda: ({}, "SNAPSHOT_UNAVAILABLE"),
                                      audit_orphan_attribution=lambda _snapshot: None)
    core._copy_poll_lock = threading.Lock()
    core._send_lock = threading.RLock()
    core._copy_ingest_lock = threading.RLock()
    core._snapshot_lock = threading.Lock()
    core._last_copy_sweep = 0.0
    core._copy_last = {}
    monkeypatch.setattr(c, "COPY_POLL_STATE_FILE", tmp_path / "copy-poll.json")
    monkeypatch.setattr(c, "CORE_RUNTIME_STATE_FILE", tmp_path / "core-runtime.json")
    monkeypatch.setattr(c, "update_xyz_position_state_from_fills", lambda *_args: None)
    return core, dedupe, ledger, copy_fill


def test_transient_copy_claim_storage_error_retries_and_books_once(monkeypatch, tmp_path):
    core, dedupe, ledger, copy_fill = make_claim_world(monkeypatch, tmp_path, "storage-retry")
    copy_id = core.matcher.copy_fill_id(copy_fill)
    real_open = c.os.open
    failed = False

    def fail_claim_once(path, flags, *args, **kwargs):
        nonlocal failed
        if not failed and "copy_fill_claims" in str(path):
            failed = True
            raise OSError("transient claim storage failure")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(c.os, "open", fail_claim_once)
    first = core.copy_poll_once()
    assert first["status"] == "COPY_ACCOUNT_POLLED"
    assert copy_id not in dedupe.export()["processed_copy_fill_ids"]
    assert copy_id not in dedupe._pending_copy
    assert ledger.sleeve(WALLET, "BTC")["signed_size"] == 0.0
    persisted_cursor = c.load_json(c.COPY_POLL_STATE_FILE, {})["last_copy_poll_ms"]
    assert c.copy_cursor_ms() == persisted_cursor
    assert persisted_cursor - c.POLL_OVERLAP_MS > copy_fill["timestamp_ms"]

    core.copy_poll_once()
    assert core._copy_poll_windows[1][0] > copy_fill["timestamp_ms"]
    assert ledger.sleeve(WALLET, "BTC")["signed_size"] == pytest.approx(0.25)
    assert c.claim_copy_fill_process_marker(copy_id) is False
    duplicate = core.copy_poll_once()
    assert duplicate["matched"] == 0
    assert ledger.sleeve(WALLET, "BTC")["signed_size"] == pytest.approx(0.25)


def test_live_uncertain_copy_claim_retries_and_books_once(monkeypatch, tmp_path):
    core, dedupe, ledger, copy_fill = make_claim_world(monkeypatch, tmp_path, "live-retry")
    copy_id = core.matcher.copy_fill_id(copy_fill)
    marker_dir = tmp_path / "copy_fill_claims"
    marker_dir.mkdir()
    marker = marker_dir / (c._safe_marker_name(copy_id) + ".claim")
    marker.write_text(f"copy_fill_id={copy_id}\r\npid={os.getpid()}\r\n", encoding="utf-8")
    with c._INFLIGHT_CLAIMS_LOCK:
        c._INFLIGHT_CLAIMS.add(copy_id)
    first = core.copy_poll_once()
    assert first["status"] == "COPY_ACCOUNT_POLLED"
    assert copy_id not in dedupe.export()["processed_copy_fill_ids"]
    assert copy_id not in dedupe._pending_copy
    assert ledger.sleeve(WALLET, "BTC")["signed_size"] == 0.0
    persisted_cursor = c.load_json(c.COPY_POLL_STATE_FILE, {})["last_copy_poll_ms"]
    assert c.copy_cursor_ms() == persisted_cursor
    assert persisted_cursor - c.POLL_OVERLAP_MS > copy_fill["timestamp_ms"]

    with c._INFLIGHT_CLAIMS_LOCK:
        c._INFLIGHT_CLAIMS.discard(copy_id)
    marker.unlink()
    core.copy_poll_once()
    assert core._copy_poll_windows[1][0] > copy_fill["timestamp_ms"]
    assert ledger.sleeve(WALLET, "BTC")["signed_size"] == pytest.approx(0.25)
    assert c.claim_copy_fill_process_marker(copy_id) is False
    duplicate = core.copy_poll_once()
    assert duplicate["matched"] == 0
    assert ledger.sleeve(WALLET, "BTC")["signed_size"] == pytest.approx(0.25)
