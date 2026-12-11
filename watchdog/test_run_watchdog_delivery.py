"""INV-ALERT-LOCK: watchdog observation and delivery state are independent."""
import datetime as dt
import importlib
import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace
from pathlib import Path

import run_watchdog

NOW = dt.datetime(2026, 12, 9, tzinfo=dt.timezone.utc)
_USE_DEFAULT_SENDER = object()


def _clean_child_env(config_path):
    """Use an explicit allowlist so child processes cannot inherit alert credentials."""
    env = {
        key: os.environ[key]
        for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")
        if os.environ.get(key)
    }
    env.update({
        key: ""
        for key in os.environ
        if key.upper().startswith(("TELEGRAM_", "GITHUB_")) or "TOKEN" in key.upper()
    })
    env.update({
        "PYTHONPATH": str(Path(run_watchdog.__file__).parent),
        "HL_LIVE_CONFIG_FILE": str(config_path),
    })
    return env


def _child_config(tmp_path, name):
    config_dir = tmp_path / "cfg"
    config_dir.mkdir(parents=True, exist_ok=True)
    path = config_dir / f"{name}.json"
    path.write_text(json.dumps({"test_only": True, "push_env": {}}), encoding="utf-8")
    return path


def _audit(tmp_path, *, stale=True, rows=()):
    audit = tmp_path / "audit"
    (audit / "append_only").mkdir(parents=True, exist_ok=True)
    created = "2020-01-01T00:00:00+00:00" if stale else NOW.isoformat()
    (audit / "exchange_account_snapshot.json").write_text(
        json.dumps({"created_at": created, "spot_usdc_read_ok": True}), encoding="utf-8"
    )
    content = "intent_id,terminal_state,action,ts\n" + "".join(
        f"{row.get('intent_id','')},{row.get('terminal_state','')},{row.get('action','')},{row.get('ts','')}\n"
        for row in rows
    )
    (audit / "append_only" / "reconciliation.csv").write_text(content, encoding="utf-8")
    env_file = tmp_path / "nonexistent.env"
    env_file.write_text("", encoding="utf-8")
    return audit, env_file


def _run_main(monkeypatch, audit, env_file, sender=_USE_DEFAULT_SENDER, *, cycles=1):
    sleeps = 0
    frozen_time = SimpleNamespace(
        datetime=type("FrozenDateTime", (), {"now": staticmethod(lambda _tz: NOW)}),
        timezone=dt.timezone,
    )
    monkeypatch.setattr(run_watchdog, "dt", frozen_time)
    # Harness (12-10): the runtime pin (Python 3.14) is covered by test_watchdog_runtime_pin. This test is about delivery,
    # so the runtime checks are stubbed (this sandbox runs 3.13 and would refuse the start with exit 2).
    monkeypatch.setattr(run_watchdog, "check_runtime_version", lambda *a, **k: None)
    monkeypatch.setattr(run_watchdog, "validate_current_runtime", lambda *a, **k: None)

    def stop_after_cycles(_seconds):
        nonlocal sleeps
        sleeps += 1
        if sleeps >= cycles:
            raise KeyboardInterrupt

    monkeypatch.setattr(run_watchdog.time, "sleep", stop_after_cycles)
    args = ["run_watchdog.py", str(audit), str(env_file)]
    if sender is _USE_DEFAULT_SENDER:
        return run_watchdog.main(args)
    return run_watchdog.main(args, alert_sender=sender)


def test_main_delivers_new_red_fault_and_persists_confirmation(tmp_path, monkeypatch):
    audit, env_file = _audit(tmp_path)
    sent = []

    assert _run_main(monkeypatch, audit, env_file, lambda message: sent.append(message) or True) == 0

    status = json.loads((audit / "watchdog_status.json").read_text(encoding="utf-8"))
    delivery = json.loads((audit / "watchdog_notifications.json").read_text(encoding="utf-8"))
    assert status["state"] == "RED"
    assert status["alerts"]
    assert len(sent) == 1
    assert set(delivery["confirmed_faults"]) == set(status["alerts"])


def test_main_retries_failed_delivery_without_escaping(tmp_path, monkeypatch):
    audit, env_file = _audit(tmp_path)
    calls = []

    def flaky_sender(message):
        calls.append(message)
        if len(calls) == 1:
            raise OSError("transport unavailable")
        return True

    assert _run_main(monkeypatch, audit, env_file, flaky_sender, cycles=2) == 0

    delivery = json.loads((audit / "watchdog_notifications.json").read_text(encoding="utf-8"))
    assert len(calls) == 2
    assert set(delivery["confirmed_faults"]) == set(json.loads(
        (audit / "watchdog_status.json").read_text(encoding="utf-8")
    )["alerts"])


def test_main_retries_sender_that_reports_delivery_failure(tmp_path, monkeypatch):
    audit, env_file = _audit(tmp_path)
    results = []

    def flaky_sender(_message):
        results.append(False if not results else True)
        return results[-1]

    assert _run_main(monkeypatch, audit, env_file, flaky_sender, cycles=2) == 0

    assert results == [False, True]
    delivery = json.loads((audit / "watchdog_notifications.json").read_text(encoding="utf-8"))
    assert delivery["confirmed_faults"]


def test_main_retries_sender_that_returns_none(tmp_path, monkeypatch):
    audit, env_file = _audit(tmp_path)
    results = []

    def sender(_message):
        results.append(None if not results else True)
        return results[-1]

    assert _run_main(monkeypatch, audit, env_file, sender, cycles=2) == 0

    assert results == [None, True]
    delivery = json.loads((audit / "watchdog_notifications.json").read_text(encoding="utf-8"))
    assert delivery["confirmed_faults"]


def test_main_refuses_a_second_runner_instance(tmp_path, monkeypatch):
    audit, env_file = _audit(tmp_path)
    monkeypatch.setattr(run_watchdog, "check_runtime_version", lambda *a, **k: None)  # harness (12-10): see _run_main
    monkeypatch.setattr(run_watchdog, "validate_current_runtime", lambda *a, **k: None)
    attempted = False

    def start_second_instance(_seconds):
        nonlocal attempted
        if attempted:
            raise KeyboardInterrupt
        attempted = True
        assert run_watchdog.main(["run_watchdog.py", str(audit), str(env_file)], alert_sender=lambda _: True) == 3
        raise KeyboardInterrupt

    monkeypatch.setattr(run_watchdog.time, "sleep", start_second_instance)

    assert run_watchdog.main(
        ["run_watchdog.py", str(audit), str(env_file)], alert_sender=lambda _: True
    ) == 0
    assert attempted


def test_main_refuses_runner_while_another_windows_process_holds_lock(tmp_path):
    if os.name != "nt":
        import pytest
        pytest.skip("Windows byte-range lock proof")
    audit, env_file = _audit(tmp_path)
    script = (
        "import sys, time; "
        f"sys.path.insert(0, {str(Path(run_watchdog.__file__).parent)!r}); "
        "from pathlib import Path; from run_watchdog import _acquire_instance_lock; "
        f"lock = _acquire_instance_lock(Path({str(audit)!r})); "
        "print('READY' if lock else 'FAILED', flush=True); time.sleep(30)"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    try:
        assert child.stdout.readline().strip() == "READY"
        assert run_watchdog.main(
            ["run_watchdog.py", str(audit), str(env_file)], alert_sender=lambda _: True
        ) == 3
    finally:
        child.terminate()
        child.wait(timeout=10)


def test_windows_process_lock_holds_through_reconciliation_rotation(tmp_path):
    if os.name != "nt":
        import pytest
        pytest.skip("Windows byte-range lock proof")
    audit, env_file = _audit(tmp_path, rows=(
        {"intent_id": "intent-a", "terminal_state": "SDK_UNAVAILABLE"},
    ))
    ready = tmp_path / "holder.ready"
    holder_calls = tmp_path / "holder.sender-calls"
    network_calls = tmp_path / "network-calls"
    module_dir = Path(run_watchdog.__file__).parent
    holder_config = _child_config(tmp_path, "rotation-holder")
    contender_config = _child_config(tmp_path, "rotation-contender")
    holder_code = (
        "import datetime as dt, os, sys, time; from pathlib import Path; "
        f"sys.path.insert(0, {str(module_dir)!r}); "
        "import run_watchdog; from run_watchdog import _acquire_instance_lock, write_once; "
        f"network_log=Path({str(network_calls)!r}); "
        "run_watchdog.urllib.request.urlopen=lambda *a, **k: (network_log.write_text('called'), "
        "(_ for _ in ()).throw(AssertionError('real network call attempted')))[1]; "
        f"audit=Path({str(audit)!r}); env_file=Path({str(env_file)!r}); "
        f"calls=Path({str(holder_calls)!r}); "
        "lock=_acquire_instance_lock(audit); "
        "assert lock is not None, 'holder could not acquire lock'; "
        "now=dt.datetime(2026, 12, 9, tzinfo=dt.timezone.utc); "
        "sender=lambda message: (calls.open('a', encoding='utf-8').write(message+'\\n'), True)[1]; "
        "write_once(audit, now, env_file, sender); "
        "recon=audit/'append_only'/'reconciliation.csv'; "
        "os.replace(recon, recon.with_name('reconciliation.20261209.1.csv')); "
        "recon.write_text('intent_id,terminal_state,action,ts\\n', encoding='utf-8'); "
        "write_once(audit, now, env_file, sender); "
        "faults=__import__('json').loads((audit/'watchdog_notifications.json').read_text())['confirmed_faults']; "
        "assert len(calls.read_text(encoding='utf-8').splitlines())==1, 'rotation redelivered a confirmed alert'; "
        "assert any(f.startswith('send row intent-a ') for f in faults), faults; "
        f"Path({str(ready)!r}).write_text('READY', encoding='utf-8'); time.sleep(30)"
    )
    holder_env = _clean_child_env(holder_config)
    contender_env = _clean_child_env(contender_config)
    no_window = subprocess.CREATE_NO_WINDOW
    holder = subprocess.Popen(
        [sys.executable, "-c", holder_code], env=holder_env, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        creationflags=no_window,
    )
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and holder.poll() is None and not ready.exists():
            time.sleep(0.01)
        assert ready.exists(), f"holder failed before rotation (exit={holder.poll()})"
        assert (audit / "append_only" / "reconciliation.20261209.1.csv").exists()

        contender_code = (
            "import sys; from pathlib import Path; "
            f"sys.path.insert(0, {str(module_dir)!r}); "
            "import run_watchdog; "
            f"network_log=Path({str(network_calls)!r}); "
            "run_watchdog.urllib.request.urlopen=lambda *a, **k: (network_log.write_text('called'), "
            "(_ for _ in ()).throw(AssertionError('real network call attempted')))[1]; "
            f"calls=Path({str(tmp_path / 'contender.sender-calls')!r}); "
            "sender=lambda message: (calls.open('a', encoding='utf-8').write(message+'\\n'), True)[1]; "
            f"sys.exit(run_watchdog.main(['run_watchdog.py', {str(audit)!r}, {str(env_file)!r}], alert_sender=sender))"
        )
        contender = subprocess.run(
            [sys.executable, "-c", contender_code], env=contender_env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=10, creationflags=no_window,
        )
        assert contender.returncode == 3
        assert "already running" in contender.stderr
        assert holder_calls.exists(), "safe fake sender was not used"
        assert not (tmp_path / "contender.sender-calls").exists(), "lock-rejected process sent an alert"
        assert not network_calls.exists(), "real network call was attempted"
        faults = json.loads((audit / "watchdog_notifications.json").read_text(encoding="utf-8"))["confirmed_faults"]
        assert any(fault.startswith("send row intent-a ") for fault in faults)
    finally:
        holder.terminate()
        holder.wait(timeout=10)


def test_main_without_sender_keeps_fault_unconfirmed(tmp_path, monkeypatch):
    audit, env_file = _audit(tmp_path)

    assert _run_main(monkeypatch, audit, env_file, None) == 0

    status = json.loads((audit / "watchdog_status.json").read_text(encoding="utf-8"))
    delivery = json.loads((audit / "watchdog_notifications.json").read_text(encoding="utf-8"))
    assert status["state"] == "RED"
    assert delivery["confirmed_faults"] == []


def test_main_uses_the_authorized_sender_by_default(tmp_path, monkeypatch):
    audit, env_file = _audit(tmp_path)
    sent = []
    monkeypatch.setattr(run_watchdog, "authorized_alert_sender", lambda message: sent.append(message) or True, raising=False)

    assert _run_main(monkeypatch, audit, env_file, cycles=1) == 0

    assert len(sent) == 1
    delivery = json.loads((audit / "watchdog_notifications.json").read_text(encoding="utf-8"))
    assert delivery["confirmed_faults"]


def test_confirmed_fault_is_once_per_active_period_across_restart(tmp_path, monkeypatch):
    audit, env_file = _audit(tmp_path)
    sent = []
    sender = lambda message: sent.append(message) or True
    _run_main(monkeypatch, audit, env_file, sender)
    importlib.reload(run_watchdog)
    _run_main(monkeypatch, audit, env_file, sender)
    assert len(sent) == 1

    _audit(tmp_path, stale=False)
    _run_main(monkeypatch, audit, env_file, sender)
    _audit(tmp_path, stale=True)
    _run_main(monkeypatch, audit, env_file, sender)
    assert len(sent) == 2


def test_reconciliation_rotation_does_not_forget_confirmed_fault(tmp_path, monkeypatch):
    failed = {"intent_id": "intent-a", "terminal_state": "SDK_UNAVAILABLE"}
    audit, env_file = _audit(tmp_path, rows=(failed,))
    sent = []
    sender = lambda message: sent.append(message) or True
    _run_main(monkeypatch, audit, env_file, sender)

    _audit(tmp_path, rows=())  # rotation temporarily omits the old reconciliation row
    _run_main(monkeypatch, audit, env_file, sender)
    _audit(tmp_path, rows=(failed,))
    _run_main(monkeypatch, audit, env_file, sender)

    assert len(sent) == 1


def test_unreadable_reconciliation_does_not_forget_confirmed_fault(tmp_path, monkeypatch):
    failed = {"intent_id": "intent-a", "terminal_state": "SDK_UNAVAILABLE"}
    audit, env_file = _audit(tmp_path, rows=(failed,))
    sent = []
    sender = lambda message: sent.append(message) or True
    _run_main(monkeypatch, audit, env_file, sender)

    reconciliation = audit / "append_only" / "reconciliation.csv"
    reconciliation.unlink()
    _run_main(monkeypatch, audit, env_file, sender)
    _audit(tmp_path, rows=(failed,))
    _run_main(monkeypatch, audit, env_file, sender)

    assert len(sent) == 1


def test_distinct_send_rows_have_distinct_fault_identities(tmp_path, monkeypatch):
    audit, env_file = _audit(
        tmp_path,
        rows=(
            {"intent_id": "intent-a", "terminal_state": "SDK_UNAVAILABLE"},
            {"intent_id": "intent-b", "terminal_state": "SDK_UNAVAILABLE"},
        ),
    )
    sent = []

    _run_main(monkeypatch, audit, env_file, sent.append)

    alerts = json.loads((audit / "watchdog_status.json").read_text(encoding="utf-8"))["alerts"]
    assert len([alert for alert in alerts if "SDK_UNAVAILABLE" in alert]) == 2
    assert "intent-a" in sent[0] and "intent-b" in sent[0]


def test_distinct_send_rows_are_observed_as_distinct_faults():
    from engine_watchdog import check_send_rows

    alerts = check_send_rows([
        {"intent_id": "intent-a", "terminal_state": "SDK_UNAVAILABLE"},
        {"intent_id": "intent-b", "terminal_state": "SDK_UNAVAILABLE"},
    ])

    assert len(alerts) == 2
    assert "intent-a" in alerts[0]
    assert "intent-b" in alerts[1]


def test_distinct_close_retry_rows_keep_distinct_fault_identities():
    from engine_watchdog import check_close_retry

    rows = [
        {
            "intent_id": intent_id,
            "terminal_state": "ENGINE_CLOSE_RETRY_REQUIRED",
            "ts": "2026-12-08T17:00:00+00:00",
        }
        for intent_id in ("close-a", "close-b")
    ]

    alerts = check_close_retry(rows, NOW)

    assert len(alerts) == 2
    assert "close-a" in alerts[0]
    assert "close-b" in alerts[1]
