#!/usr/bin/env python3
"""Network-aware Hyperliquid health monitor. No process control or order actions."""
import datetime
import csv
import hashlib
import io
import json
import logging
import logging.handlers
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
CONFIG_PATH = TOOLS / "hl_monitor.json"
ALERTS_PATH = TOOLS / "hl_alerts.json"
LOG_PATH = TOOLS / "hl_monitor.log"
ACTION_LOG_PATH = TOOLS / "hl_monitor_actions.log"
STATE_PATH = TOOLS / "hl_monitor_state.json"
LOCK_PATH = TOOLS / "hl_monitor.lock"
ROUTER_HEARTBEAT_PATH = TOOLS / "router_heartbeat.json"
GH_API_SCRIPT = Path(r"C:\Users\wigmore\.hermes\scripts\gh_api.py")
CREATE_NO_WINDOW = 0x08000000
LOGGER = logging.getLogger("trading_stack.hl_monitor")
LOCK_HANDLE = None


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def read_config():
    with CONFIG_PATH.open("r", encoding="utf-8-sig") as stream:
        config = json.load(stream)
    if not isinstance(config, dict):
        raise ValueError("hl_monitor.json must contain an object")
    # A separate process does not inherit the engine's environment, so a config value can silently point at a
    # stale fallback directory (it did for six days: 512,972 s). The pair's start writes a one-line pointer; when it
    # is present it wins, so a restart cannot strand this monitor on an old directory again.
    pointer = TOOLS.parent / "CURRENT_AUDIT_DIR"
    try:
        pointed = pointer.read_text(encoding="utf-8-sig").strip().splitlines()[0].strip() if pointer.exists() else ""
    except OSError:
        pointed = ""
    audit_dir = Path(pointed or str(config["audit_dir"])).expanduser()
    if not audit_dir.is_absolute():
        audit_dir = (TOOLS.parent / audit_dir).resolve()
    config["audit_dir_source"] = "CURRENT_AUDIT_DIR pointer" if pointed else "hl_monitor.json"
    ports = config.get("ports", [8031, 8040])
    if not isinstance(ports, list):
        ports = [8031, 8040]
    config["audit_dir"] = audit_dir
    config["network_label"] = str(config.get("network_label", "")).strip().lower()
    config["ports"] = [int(port) for port in ports]
    config["test_queue"] = Path(str(config.get(
        "test_queue", TOOLS.parent / "hl-build3-testnet-cert-evidence" / "run5" / "test_queue.json"
    ))).expanduser()
    if not config["test_queue"].is_absolute():
        config["test_queue"] = (TOOLS.parent / config["test_queue"]).resolve()
    return config


def configure_logging():
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        str(LOG_PATH), maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    LOGGER.setLevel(logging.INFO)
    LOGGER.handlers[:] = [handler]
    LOGGER.propagate = False


def acquire_singleton():
    global LOCK_HANDLE
    handle = LOCK_PATH.open("a+b")
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        LOCK_HANDLE = handle
        return True
    except (OSError, ImportError):
        handle.close()
        return False


def load_state():
    try:
        with STATE_PATH.open("r", encoding="utf-8") as stream:
            state = json.load(stream)
        if isinstance(state, dict):
            state.setdefault("auto_send_false_since", None)
            state.setdefault("action_last", {})
            state.setdefault("action_history", [])
            state.setdefault("github_last", {})
            state.setdefault("push_last", {})
            return state
    except (OSError, ValueError):
        pass
    return {"auto_send_false_since": None, "action_last": {}, "action_history": [],
            "github_last": {}, "push_last": {}}


def port_is_up(port):
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=2.0):
            return True
    except OSError:
        return False


def file_age(path, now):
    try:
        return max(0.0, now - Path(path).stat().st_mtime)
    except OSError:
        return None


def roster_from_live_config(audit_dir, fallback=None):
    """The engine's live_config.json wallet map is the source of truth; the monitor's own list is only a fallback."""
    try:
        with (Path(audit_dir) / "live_config.json").open("r", encoding="utf-8") as stream:
            wallets = json.load(stream).get("wallets")
    except (OSError, ValueError, AttributeError):
        wallets = None
    if isinstance(wallets, dict) and wallets:
        return [str(addr).strip().lower() for addr in wallets.keys() if str(addr).strip()]
    return list(fallback or [])


# fill_trace.jsonl row kinds that record a leader fill observed by the engine (HL_Live_Copy_Service_Core.py
# writes these). Process and release rows (proc_start, proc_end, released_unaccepted) are not fills.
FILL_TRACE_FILL_KINDS = frozenset({"poll_dispatched", "poll_queue_full", "late_closed_row", "catchup_net_zero"})


def leader_fills_arriving(path, roster, now, window_seconds=15 * 60, tail_bytes=2 * 1024 * 1024):
    """True only when a recent non-heartbeat row names a roster wallet (fill_trace stores 10-char prefixes)."""
    prefixes = {str(addr).strip().lower()[:10] for addr in (roster or []) if str(addr).strip()}
    if not prefixes:
        return False
    try:
        with Path(path).open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            stream.seek(max(0, size - tail_bytes), os.SEEK_SET)
            data = stream.read().decode("utf-8", errors="replace")
    except OSError:
        return False
    lines = data.splitlines()
    if size > tail_bytes and lines:
        lines = lines[1:]  # first line may be cut mid-row
    for line in lines:
        try:
            row = json.loads(line)
        except (TypeError, ValueError):
            continue
        if not isinstance(row, dict):
            continue
        if str(row.get("k", "")) not in FILL_TRACE_FILL_KINDS:
            continue
        wallet = str(row.get("w", "")).strip().lower()[:10]
        if wallet not in prefixes:
            continue
        # Judge the fill itself: t is the leader fill's time. ts is when the engine wrote the row, and a
        # poll_dispatched row is also written when an old fill is re-offered.
        try:
            ts = float(row.get("t", 0))
        except (TypeError, ValueError):
            continue
        if ts > 1e12:  # milliseconds
            ts /= 1000.0
        if 0 <= now - ts < window_seconds:
            return True
    return False


def headroom_event_alerts(path):
    path = Path(path)
    try:
        with path.open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            stream.seek(max(0, size - 2 * 1024 * 1024), os.SEEK_SET)
            if size > 2 * 1024 * 1024:
                stream.readline()
            lines = stream.read().decode("utf-8", "replace").splitlines()
    except FileNotFoundError:
        # No rate-limit writer in this deployment: absence is not an incident.
        return []
    except OSError:
        return ["headroom_events.jsonl is unavailable"]

    latest = {}
    for line in lines:
        try:
            event = json.loads(line)
        except (TypeError, ValueError):
            continue
        if not isinstance(event, dict):
            continue
        resource = str(event.get("resource", "unknown"))
        detail = str(event.get("detail", ""))
        relevant = resource.lower().startswith("refusal") or re.search(
            r"\b429\b|rate.?limit|too many requests|refus", resource + " " + detail, re.I
        )
        if relevant:
            latest[resource] = event

    alerts = []
    for resource, event in latest.items():
        if str(event.get("level", "")).upper() in ("OK", "NORMAL", "CLEAR", "RESOLVED"):
            continue
        detail = " ".join(str(event.get("detail", "")).split())[:240]
        alerts.append("headroom 429/refusal %s %s%s" % (
            resource, str(event.get("level", "event")).upper(), (": " + detail) if detail else ""
        ))
    return alerts


def push_settings(config):
    values = config.get("push_env", {})
    if not isinstance(values, dict) or not values:
        return None
    token_env = str(values.get("bot_token", "TELEGRAM_BOT_TOKEN"))
    chat_env = str(values.get("chat_id", "TELEGRAM_CHAT_ID"))
    token = os.environ.get(token_env, "").strip()
    chat_id = os.environ.get(chat_env, "").strip()
    if not token or not chat_id:
        return None
    return token, chat_id


def telegram_push(config, alert):
    return telegram_push_text(config, "HL monitor: " + str(alert))


_TELEGRAM_UNSET_LOGGED = False


def telegram_push_text(config, message):
    global _TELEGRAM_UNSET_LOGGED
    settings = push_settings(config)
    if settings is None:
        # Missing Telegram settings must be loud, once: alerts are NOT reaching anyone.
        if not _TELEGRAM_UNSET_LOGGED:
            _TELEGRAM_UNSET_LOGGED = True
            LOGGER.error("TELEGRAM alerts are OFF: TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID are not set for this monitor")
        return None
    token, chat_id = settings
    message = " ".join(str(message).splitlines())
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": message}).encode("utf-8")
    request = urllib.request.Request(
        "https://api.telegram.org/bot%s/sendMessage" % token,
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            ok = 200 <= response.status < 300
            LOGGER.info("Telegram push returned HTTP %s", response.status)
            return ok
    except urllib.error.HTTPError as exc:
        # Log status and Telegram's description only. Never the URL, which contains the bot token.
        description = ""
        try:
            description = str(json.loads(exc.read().decode("utf-8", errors="replace")).get("description", ""))
        except Exception:
            pass
        LOGGER.warning("Telegram push failed: HTTP %s %s", exc.code, description[:200])
        return False
    except Exception as exc:
        LOGGER.warning("Telegram push failed before a response: %s", type(exc).__name__)
        return False


def collect_red_faults(config, state=None):
    """Read the engine's published fault files and return stable keys with safe labels."""
    audit_dir = Path(config["audit_dir"])
    state = state if isinstance(state, dict) else {}
    faults = {}

    integrity_path = audit_dir / "live_integrity_status.json"
    try:
        with integrity_path.open("r", encoding="utf-8") as stream:
            integrity = json.load(stream)
        # Schema the engine writes (HL_Live_Copy_Service_Core): top-level status/reasons, and under
        # hard_copy_invariant: counts, active_red_rows and missed_terminal_rows. There is no "rows" key.
        if (not isinstance(integrity, dict) or not isinstance(integrity.get("status"), str)
                or not isinstance(integrity.get("reasons"), list)):
            raise ValueError("integrity status shape is invalid")
        hard = integrity.get("hard_copy_invariant")
        if not isinstance(hard, dict) or not isinstance(hard.get("counts"), dict):
            raise ValueError("integrity hard_copy_invariant shape is invalid")
        active = hard.get("active_red_rows")
        missed = hard.get("missed_terminal_rows")
        if not isinstance(active, list) or not isinstance(missed, list):
            raise ValueError("integrity row lists are invalid")
        for row in active:
            if not isinstance(row, dict):
                raise ValueError("integrity row is invalid")
            row_id = row.get("row_id", row.get("id"))
            if row_id is None:
                raise ValueError("active integrity row has no id")
            faults["integrity:%s" % row_id] = "HL RED: integrity fault"
        # A leader trade the engine recorded as missed is red until it is resolved.
        for index, row in enumerate(missed):
            if not isinstance(row, dict):
                raise ValueError("missed integrity row is invalid")
            row_id = row.get("row_id", row.get("id", index))
            faults["missed:%s" % row_id] = "HL RED: missed leader trade"
    except Exception:
        faults["input:integrity"] = "HL RED: integrity status unavailable"

    recon_path = audit_dir / "append_only" / "reconciliation.csv"
    close_faults = state.get("close_faults", {})
    if not isinstance(close_faults, dict):
        close_faults = {}
    state["close_faults"] = close_faults
    close_latest = state.get("close_latest", {})
    if not isinstance(close_latest, dict):
        close_latest = {}
    state["close_latest"] = close_latest

    def intent_identity(row):
        intent_id = str(row.get("intent_id") or "").strip()
        if intent_id:
            return intent_id
        stable_values = [
            row.get("created_at_ms") or row.get("created_at") or row.get("ts") or "",
            row.get("coin") or "",
            row.get("sleeve_id") or row.get("sleeve") or "",
            row.get("oid") or row.get("client_order_id") or "",
            row.get("action") or "",
        ]
        return hashlib.sha256("|".join(map(str, stable_values)).encode("utf-8")).hexdigest()[:16]

    try:
        path_key = str(recon_path.resolve())
        size = recon_path.stat().st_size
        cursor = state.get("recon_cursor")
        if not isinstance(cursor, dict) or cursor.get("path") != path_key or size < int(cursor.get("offset", 0)):
            cursor = None
        with recon_path.open("rb") as stream:
            if cursor is None:
                stream.seek(0)
                header_line = stream.readline()
                header = next(csv.reader([header_line.decode("utf-8-sig")])) if header_line else []
                if not header or not {"status", "terminal_state", "action"}.issubset(header):
                    raise ValueError("reconciliation header missing")
                start = max(0, size - 8 * 1024 * 1024)
                stream.seek(start)
                offset = len(header_line) if start == 0 else start
                drop_partial = start > 0
                if drop_partial:
                    discarded = stream.readline()
                    if discarded.endswith(b"\n"):
                        offset += len(discarded)
                    else:
                        offset = size
                cursor = {"path": path_key, "offset": offset, "size_seen": size,
                          "header": header, "drop_partial": drop_partial and offset == size}
            else:
                header = cursor.get("header")
                if not isinstance(header, list) or not header:
                    raise ValueError("reconciliation header missing")
                offset = int(cursor.get("offset", 0))
                drop_partial = bool(cursor.get("drop_partial", False))
            stream.seek(offset)
            chunk = stream.read(max(0, size - offset))
            newline = chunk.rfind(b"\n")
            complete = chunk[:newline + 1] if newline >= 0 else b""
            if drop_partial and complete:
                first_newline = complete.find(b"\n")
                complete = complete[first_newline + 1:]
                drop_partial = False
            next_offset = offset + (newline + 1 if newline >= 0 else 0)
            reader = csv.DictReader(io.StringIO(complete.decode("utf-8-sig")), fieldnames=header)
            markers = ("EXIT_RECOVERY_REQUIRED", "SLOW_SEND_PATH",
                       "MANUAL_EXIT_RECOVERY_REQUIRED", "EXIT_RECOVERY_QUEUE_FAILED")
            for row in reader:
                if not row or all(value is None for value in row.values()):
                    continue
                text = " ".join(str(row.get(name) or "") for name in
                                ("status", "terminal_state", "action")).upper()
                if "OWNERSHIP_GATE" in text or "NO_SLEEVE" in text:
                    continue
                intent = intent_identity(row)
                key = "close:%s" % intent
                failed = (any(marker in text for marker in markers)
                          and ("REJECT" in text or "RECOVERY_REQUIRED" in text or "QUEUE_FAILED" in text))
                close_latest.pop(intent, None)
                close_latest[intent] = "FAILURE" if failed else "OK"
                if failed:
                    close_faults[key] = "HL RED: close failure"
                else:
                    close_faults.pop(key, None)
            for intent in list(close_latest)[:-500]:
                del close_latest[intent]
            state["recon_cursor"] = {"path": path_key, "offset": next_offset,
                                     "size_seen": size, "header": header,
                                     "drop_partial": drop_partial}
    except Exception:
        faults["input:reconciliation"] = "HL RED: reconciliation status unavailable"
    else:
        faults.update(close_faults)

    watchdog_path = audit_dir / "watchdog_status.json"
    try:
        with watchdog_path.open("r", encoding="utf-8") as stream:
            watchdog = json.load(stream)
        if (not isinstance(watchdog, dict) or not isinstance(watchdog.get("alerts"), list)
                or not isinstance(watchdog.get("written_at"), str)):
            raise ValueError("watchdog status shape is invalid")
        status = str(watchdog.get("state", "")).upper()
        if status not in ("RED", "GREEN"):
            raise ValueError("watchdog state is invalid")
        if status == "RED":
            alerts = [alert.strip() for alert in watchdog["alerts"]
                      if isinstance(alert, str) and alert.strip()]
            if not alerts:
                faults["watchdog:unparsed"] = "HL RED: watchdog fault"
            for alert in alerts:
                lowered = alert.lower()
                env = re.match(r"^engine env missing name\s+(\S+)", alert, re.IGNORECASE)
                send = re.match(r"^send returned\s+(\S+)", alert, re.IGNORECASE)
                if env:
                    key = "watchdog:env:%s" % env.group(1)
                elif send:
                    key = "watchdog:send:%s" % send.group(1)
                elif lowered.startswith("close retry row"):
                    key = "watchdog:close_retry"
                elif lowered.startswith("exchange snapshot"):
                    key = "watchdog:snapshot"
                elif lowered.startswith("send row missing"):
                    key = "watchdog:send_missing"
                else:
                    words = re.sub(r"\d+", "", alert).lower().split()[:3]
                    key = "watchdog:other:" + " ".join(words)
                faults[key] = "HL RED: watchdog fault"
    except Exception:
        faults["input:watchdog"] = "HL RED: watchdog status unavailable"

    try:
        with (audit_dir / "live_service_state.json").open("r", encoding="utf-8") as stream:
            service_state = json.load(stream)
        age = service_state.get("oldest_active_exit_guard_age_ms") if isinstance(service_state, dict) else None
        if isinstance(age, (int, float)) and not isinstance(age, bool) and age > 300000:
            label = service_state.get("oldest_active_exit_guard_label") or "active exit guard"
            label = str(label)
            faults["pending_exit:%s" % label] = "HL RED: exit guard active over 5 minutes: %s" % label
    except (OSError, ValueError, TypeError):
        pass
    return faults


def process_red_faults(config, state):
    try:
        faults = collect_red_faults(config, state)
    except Exception:
        faults = {"input:red_fault_monitor": "HL RED: fault monitor unavailable"}
    red_sent = state.get("red_sent", [])
    if not isinstance(red_sent, (list, set, tuple)):
        red_sent = []
    previous = set(str(key) for key in red_sent)
    current = set(faults)
    state["red_sent"] = sorted(previous & current)
    new_faults = current - previous
    red_alerts = []
    for key in sorted(current):
        alert = faults[key]
        red_alerts.append(alert)
        if key in new_faults:
            try:
                if telegram_push_text(config, alert) is True:
                    state["red_sent"].append(key)
                    atomic_json(STATE_PATH, state)
            except Exception:
                LOGGER.warning("Could not send a RED fault alert")
    state["red_sent"] = sorted(set(state["red_sent"]))
    return red_alerts


def engine_process_present():
    """Return True/False for the copy-engine process, or None if it cannot be checked."""
    if os.name != "nt":
        return None
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / (
        "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    if not powershell.is_file():
        return None
    query = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "$p=Get-CimInstance Win32_Process | Where-Object { "
        "($_.Name -match '^pythonw?\\.exe$') -and $_.CommandLine -and "
        "($_.CommandLine -match 'HL_Live_Copy_Service_Core\\.py|HL_Copy_Engine_SSOT\\.py') }; "
        "if($p){'RUNNING'}else{'MISSING'}"
    )
    try:
        result = subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command", query],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=12,
            creationflags=CREATE_NO_WINDOW, check=False,
        )
        if result.returncode != 0:
            return None
        answer = (result.stdout or "").strip().upper()
        if answer == "RUNNING":
            return True
        if answer == "MISSING":
            return False
    except (OSError, subprocess.SubprocessError):
        LOGGER.exception("Could not inspect the engine process")
    return None


def parse_epoch(value):
    try:
        parsed = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


def router_heartbeat_age(now):
    try:
        with ROUTER_HEARTBEAT_PATH.open("r", encoding="utf-8-sig") as stream:
            heartbeat = json.load(stream)
        if not isinstance(heartbeat, dict):
            return None
        timestamp = parse_epoch(heartbeat.get("ts"))
        return max(0.0, now - timestamp) if timestamp is not None else None
    except (OSError, ValueError):
        return None


def count_live_wallets(live_config):
    wallets = live_config.get("wallets", {}) if isinstance(live_config, dict) else {}
    entries = wallets.values() if isinstance(wallets, dict) else wallets if isinstance(wallets, list) else []
    return sum(
        1 for wallet in entries
        if isinstance(wallet, dict)
        and str(wallet.get("mode", "")).strip().upper() == "LIVE"
        and wallet.get("enabled", True) is not False
    )


def restore_live_wallets(config, live_config):
    """Testnet only: POST LIVE for configured wallets that are not LIVE. Returns restored list."""
    wallets = live_config.get("wallets", {}) if isinstance(live_config, dict) else {}
    port = config["ports"][0]
    restored = []
    for addr in config.get("restore_wallets", []):
        if str(wallets.get(addr, {}).get("mode", "")).strip().upper() == "LIVE":
            continue
        body = json.dumps({"wallet": addr, "mode": "LIVE"}).encode("utf-8")
        req = urllib.request.Request(
            "http://127.0.0.1:%d/api/live-config/set-mode" % port, data=body,
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10):
                restored.append(addr)
        except Exception as exc:
            LOGGER.warning("restore %s failed: %s", addr[:10], exc)
    return restored


def append_action_log(message, key=None, state=None, now=None):
    if key and isinstance(state, dict):
        action_log_last = state.setdefault("action_log_last", {})
        if not isinstance(action_log_last, dict):
            action_log_last = state["action_log_last"] = {}
        try:
            if (now if now is not None else time.time()) - float(action_log_last.get(key, 0.0)) < 600:
                return
        except (TypeError, ValueError):
            pass
        action_log_last[key] = now if now is not None else time.time()
        try:
            atomic_json(STATE_PATH, state)
        except Exception:
            LOGGER.exception("Could not persist action-log throttle state")
    try:
        ACTION_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with ACTION_LOG_PATH.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write("%s %s\n" % (utc_now(), " ".join(str(message).splitlines())))
    except OSError:
        LOGGER.exception("Could not append to hl_monitor_actions.log")


def reserve_action_slot(state, action_key, now):
    last = state.setdefault("action_last", {})
    if not isinstance(last, dict):
        last = state["action_last"] = {}
    history = state.setdefault("action_history", [])
    if not isinstance(history, list):
        history = state["action_history"] = []
    recent = []
    for item in history:
        try:
            epoch = float(item)
        except (TypeError, ValueError):
            continue
        if now - epoch < 3600:
            recent.append(epoch)
    state["action_history"] = recent
    try:
        previous = float(last.get(action_key, 0.0))
    except (TypeError, ValueError):
        previous = 0.0
    if now - previous < 600:
        return False, "this action was attempted less than 10 minutes ago"
    if len(recent) >= 3:
        return False, "the three-actions-per-hour limit is reached"
    last[action_key] = now
    recent.append(now)
    state["action_history"] = recent
    try:
        atomic_json(STATE_PATH, state)
    except Exception:
        LOGGER.exception("Could not persist self-remediation rate-limit state")
        return False, "rate-limit state could not be persisted"
    return True, ""


def pending_auto_item(queue, prefix):
    terminal = {"done", "completed", "failed", "cancelled", "archived"}
    for item in queue:
        if not isinstance(item, dict) or not str(item.get("id", "")).startswith(prefix):
            continue
        status = str(item.get("status", "")).strip().lower()
        if status not in terminal:
            return str(item.get("id", prefix))
    return None


def add_agent_alert(candidates, key, alert, action_taken, needs_agent):
    candidates.append({
        "key": str(key),
        "alert": " ".join(str(alert).split()),
        "action_taken": " ".join(str(action_taken).split()),
        "needs_agent": " ".join(str(needs_agent).split()),
    })


def queue_runner_action(config, state, now, action_key, prefix, steps, alerts, actions, candidates):
    action_name = "AUTO-REARM" if prefix == "AUTO-rearm" else "AUTO-RESTART"
    if config["network_label"] != "testnet":
        alert = "%s condition detected on %s; runner queue unchanged (testnet only)" % (
            action_name, config["network_label"] or "unlabelled network"
        )
        alerts.append(alert)
        actions.append({"type": action_name.lower(), "status": "skipped_network", "ts": utc_now()})
        append_action_log(alert, action_key, state, now)
        add_agent_alert(candidates, action_key + "_mainnet", alert,
                        "no queue write because network_label is not testnet",
                        "inspect the mainnet condition and take an operator-approved action")
        return

    path = config["test_queue"]
    try:
        with path.open("r", encoding="utf-8-sig") as stream:
            queue = json.load(stream)
        if not isinstance(queue, list):
            raise ValueError("test_queue.json must contain a JSON list")
    except FileNotFoundError:
        queue = []
    except Exception as exc:
        alert = "%s queue unreadable; no action queued (%s)" % (action_name, type(exc).__name__)
        alerts.append(alert)
        actions.append({"type": action_name.lower(), "status": "queue_unreadable", "ts": utc_now()})
        append_action_log(alert, action_key, state, now)
        add_agent_alert(candidates, action_key + "_queue_error", alert, "queue write skipped",
                        "inspect test_queue.json and handle the engine condition")
        return

    existing = pending_auto_item(queue, prefix)
    if existing:
        alert = "%s already pending as %s; duplicate not queued" % (action_name, existing)
        alerts.append(alert)
        actions.append({"type": action_name.lower(), "status": "skipped_pending", "id": existing,
                        "ts": utc_now()})
        append_action_log(alert, action_key, state, now)
        add_agent_alert(candidates, action_key + "_pending", alert, "existing runner item left pending",
                        "confirm the pending runner item is processed")
        return

    allowed, limit_reason = reserve_action_slot(state, action_key, now)
    if not allowed:
        alert = "%s suppressed: %s" % (action_name, limit_reason)
        alerts.append(alert)
        actions.append({"type": action_name.lower(), "status": "rate_limited", "ts": utc_now(),
                        "reason": limit_reason})
        append_action_log(alert, action_key, state, now)
        add_agent_alert(candidates, action_key + "_rate_limited", alert, "self-remediation rate limit held",
                        "review the unresolved engine condition and decide whether a manual action is needed")
        return

    item_id = prefix + "-" + datetime.datetime.fromtimestamp(
        now, datetime.timezone.utc
    ).strftime("%H%M%S")
    if any(isinstance(item, dict) and item.get("id") == item_id for item in queue):
        alert = "%s id collision for %s; no runner item queued" % (action_name, item_id)
        alerts.append(alert)
        actions.append({"type": action_name.lower(), "status": "id_collision", "id": item_id,
                        "ts": utc_now()})
        append_action_log(alert, action_key, state, now)
        add_agent_alert(candidates, action_key + "_id_collision", alert, "queue write skipped",
                        "inspect the queue and choose a unique action id")
        return

    queue.append({"id": item_id, "steps": steps})
    try:
        atomic_json(path, queue)
    except Exception as exc:
        alert = "%s queue write failed (%s)" % (action_name, type(exc).__name__)
        alerts.append(alert)
        actions.append({"type": action_name.lower(), "status": "write_failed", "id": item_id,
                        "ts": utc_now()})
        append_action_log(alert, action_key, state, now)
        add_agent_alert(candidates, action_key + "_write_error", alert, "atomic queue write failed",
                        "inspect test_queue.json and take an approved recovery action")
        return

    alert = "%s queued %s" % (action_name, item_id)
    action = {"type": action_name.lower(), "status": "queued", "id": item_id,
              "steps": steps, "ts": utc_now()}
    alerts.append(alert)
    actions.append(action)
    append_action_log(alert, action_key, state, now)
    LOGGER.warning(alert)
    add_agent_alert(candidates, action_key + "_queued", alert, "queued runner action " + item_id,
                    "confirm the runner processes the queued action and health recovers")


def python_console_executable():
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        sibling = executable.with_name("python.exe")
        if sibling.is_file():
            return str(sibling)
    return str(executable)


def notify_agent(config, state, now, candidate):
    last_by_alert = state.setdefault("github_last", {})
    if not isinstance(last_by_alert, dict):
        last_by_alert = state["github_last"] = {}
    key = str(candidate.get("key", candidate.get("alert", "unknown")))
    try:
        previous = float(last_by_alert.get(key, 0.0))
    except (TypeError, ValueError):
        previous = 0.0
    if now - previous < 15 * 60:
        return False

    timestamp = utc_now()
    message = "MONITOR ALERT %s: %s; action taken: %s; needs agent: %s" % (
        timestamp, candidate.get("alert", "unknown"), candidate.get("action_taken", "none"),
        candidate.get("needs_agent", "review the monitor alert"),
    )
    message = " ".join(message.split())
    last_by_alert[key] = now
    try:
        atomic_json(STATE_PATH, state)
    except Exception:
        LOGGER.exception("Could not persist GitHub notification throttle state")
        return False

    temp_path = None
    posted = False
    try:
        fd, temp_name = tempfile.mkstemp(prefix="hl_monitor_issue_", suffix=".md", dir=str(TOOLS))
        temp_path = Path(temp_name)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            # gh_api.py refuses header-less posts (RTRCRIT1609), so the alert must
            # carry a full envelope or it is silently never published.
            nonce = uuid.uuid4().hex[:12]
            msg_id = "MONITOR-%s-%s" % (
                datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ"), nonce[:6])
            stream.write("\n".join([
                "HERMES-CTL 1",
                "TO: claude:project-controller",
                "FROM: hermes:monitor",
                "MSG-ID: %s" % msg_id,
                "REPLY-TO: -",
                "TYPE: alert",
                "NONCE: %s" % nonce,
                "",
                message,
                "",
                "[msgid %s]" % msg_id,
            ]) + "\n")
        if not GH_API_SCRIPT.is_file():
            LOGGER.error("GitHub API helper is missing: %s", GH_API_SCRIPT)
        else:
            output_path = TOOLS / "hl_monitor_gh_api.log"
            child_env = os.environ.copy()
            child_env["GIT_TERMINAL_PROMPT"] = "0"
            child_env["GCM_INTERACTIVE"] = "never"
            with output_path.open("a", encoding="utf-8") as output:
                result = subprocess.run(
                    [python_console_executable(), str(GH_API_SCRIPT), "post",
                     "binancebotty-bot/hyperliquid-build3-repair", "3", str(temp_path), str(temp_path)],
                    cwd=str(TOOLS.parent), stdin=subprocess.DEVNULL,
                    stdout=output, stderr=subprocess.STDOUT, timeout=100,
                    creationflags=CREATE_NO_WINDOW, check=False, env=child_env,
                )
            posted = result.returncode == 0
            if posted:
                LOGGER.warning("Posted monitor alert to hyperliquid-build3-repair issue #3 (%s)", key)
            else:
                LOGGER.error("GitHub issue notification returned %s for %s", result.returncode, key)
    except (OSError, subprocess.SubprocessError):
        LOGGER.exception("Could not post monitor alert to GitHub issue #3")
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink()
            except OSError:
                pass
    if push_settings(config) is not None:
        telegram_push_text(config, message)
    return posted


def monitor_cycle(state):
    config = read_config()
    now = time.time()
    audit_dir = config["audit_dir"]
    alerts = []
    actions = []
    agent_alerts = []

    for port in config["ports"]:
        if not port_is_up(port):
            alerts.append("127.0.0.1:%d is down" % port)

    ws_age = file_age(audit_dir / "live_ws_health.json", now)
    send_age = file_age(audit_dir / "append_only" / "send_attempts.csv", now)
    ws_fresh = ws_age is not None and ws_age < 180
    send_fresh = send_age is not None and send_age < 15 * 60
    roster = roster_from_live_config(audit_dir, config.get("restore_wallets"))
    fills_fresh = leader_fills_arriving(audit_dir / "fill_trace.jsonl", roster, now)
    if not ws_fresh:
        alerts.append("live_ws_health.json is missing or older than 180 seconds")
    # A quiet send_attempts.csv is normal when nothing is being copied. It is only a
    # fault when leader fills are still arriving and no send attempt is recorded.
    if not send_fresh and fills_fresh:
        alerts.append("send_attempts.csv is missing or older than 15 minutes while leader fills are arriving")
    engine_live = engine_process_present()
    if engine_live is False:
        alerts.append("copy engine process is missing")
    elif engine_live is None:
        LOGGER.warning("Engine process presence could not be verified")

    live_config = None
    auto_send_false = False
    try:
        with (audit_dir / "live_config.json").open("r", encoding="utf-8") as stream:
            live_config = json.load(stream)
        auto_send_false = live_config.get("auto_send_enabled") is False
        if auto_send_false:
            alert = "live_config.json auto_send_enabled is false"
            alerts.append(alert)
            if state.get("auto_send_false_since") is None:
                state["auto_send_false_since"] = now
        elif live_config.get("auto_send_enabled") is True:
            state["auto_send_false_since"] = None
    except Exception:
        state["auto_send_false_since"] = None
        alerts.append("live_config.json is missing or unreadable")

    false_since = state.get("auto_send_false_since")
    try:
        false_duration = now - float(false_since) if false_since is not None else 0.0
    except (TypeError, ValueError):
        false_duration = 0.0
        state["auto_send_false_since"] = now if auto_send_false else None
    if auto_send_false and state.get("auto_send_false_since") is not None and false_duration >= 120:
        if engine_live is True and ws_fresh:
            queue_runner_action(
                config, state, now, "auto_rearm", "AUTO-rearm", [{"do": "arm"}],
                alerts, actions, agent_alerts,
            )
        elif config["network_label"] == "mainnet":
            alert = "auto_send_enabled has been false for at least 120 seconds; engine is not live, no rearm queued"
            alerts.append(alert)
            add_agent_alert(agent_alerts, "auto_rearm_mainnet_engine_not_live", alert,
                            "no queue write because the engine is not live and network is mainnet",
                            "inspect the mainnet engine and auto_send state")

    engine_stale_for_restart = ws_age is None or ws_age > 5 * 60
    if engine_live is False or engine_stale_for_restart:
        if engine_live is None and not engine_stale_for_restart:
            pass
        else:
            # INVARIANT (controller ruling 2026-10-26): a watchdog may ALERT, never restart or arm.
            # This block used to queue [restart, arm], i.e. start the engine AND turn sending on.
            # On 2026-10-26 that payload was found pending as AUTO-restart-110928 while the engine
            # was deliberately stopped. Alert only; the 15-minute throttle lives in notify_agent.
            _dir_age = file_age(audit_dir, now)
            alert = ("engine restart condition detected (engine_live=%s, ws_age=%s, dir=%s, "
                     "dir_source=%s, dir_age_s=%s); ALERT ONLY - "
                     "this monitor never restarts or arms the engine"
                     % (engine_live, ws_age, audit_dir, config.get("audit_dir_source"),
                        None if _dir_age is None else int(_dir_age)))
            if _dir_age is not None and _dir_age > 300:
                alert += (" STALE_OR_FALLBACK_DIRECTORY: the directory being read is %.0f s old (%s) - a separate "
                          "process without the engine environment must be handed the audit dir explicitly"
                          % (_dir_age, audit_dir))
            alerts.append(alert)
            actions.append({"type": "engine_restart", "status": "alert_only", "ts": utc_now()})
            append_action_log(alert, "engine_restart_alert_only", state, now)
            add_agent_alert(agent_alerts, "engine_restart_alert_only", alert,
                            "alert only by invariant; no runner item queued",
                            "start the engine deliberately if that is what is wanted")

    if isinstance(live_config, dict):
        live_wallet_count = count_live_wallets(live_config)
        backups = list(audit_dir.glob("live_config.json.bak_before_live10_*"))
        if live_wallet_count < 8 and config["network_label"] == "testnet" and config.get("restore_wallets"):
            restored = restore_live_wallets(config, live_config)
            alert = "TESTNET live wallet count %d (<8); auto-restored to LIVE: %s" % (
                live_wallet_count, ", ".join(w[:10] for w in restored) or "none")
            alerts.append(alert)
            append_action_log(alert, "testnet_live_restore", state, now)
        elif live_wallet_count < 8 and backups:
            restore_command = r"python tools\restore_live_config.py --execute"
            alert = ("CRITICAL live_config.json has %d LIVE wallets (<8) while a "+
                     "live_config.json.bak_before_live10_* backup exists; restore command: %s") % (
                         live_wallet_count, restore_command
                     )
            alerts.append(alert)
            action = {"type": "critical_live_wallet_count", "status": "manual_restore_required",
                      "live_wallets": live_wallet_count, "backup_count": len(backups), "ts": utc_now(),
                      "restore_command": restore_command}
            actions.append(action)
            append_action_log(alert + "; config left untouched", "critical_live_wallet_count", state, now)
            add_agent_alert(agent_alerts, "critical_live_wallet_count", alert,
                            "no config write; restore command supplied to the agent",
                            "review the backup and run " + restore_command + " if it is the approved recovery")

    alerts.extend(headroom_event_alerts(audit_dir / "alerts" / "headroom_events.jsonl"))

    send_path = audit_dir / "append_only" / "send_attempts.csv"
    try:
        if send_path.stat().st_size > 400 * 1024 * 1024:
            alerts.append("send_attempts.csv is larger than 400 MB")
    except OSError:
        pass
    try:
        if (audit_dir / "clean_core_runtime_state.json").stat().st_size > 60 * 1024 * 1024:
            alerts.append("clean_core_runtime_state.json is larger than 60 MB")
    except OSError:
        pass

    heartbeat_age = router_heartbeat_age(now)
    if heartbeat_age is None or heartbeat_age > 10 * 60:
        alert = "router heartbeat is missing or older than 10 minutes"
        alerts.append(alert)
        add_agent_alert(agent_alerts, "router_heartbeat_stale", alert,
                        "no router action taken by the monitor",
                        "inspect the router process, its lock, and router_supervisor.log")

    try:
        red_alerts = process_red_faults(config, state)
    except Exception:
        red_alerts = ["HL RED: fault monitor unavailable"]
        try:
            state["red_sent"] = ["input:red_fault_monitor"]
            atomic_json(STATE_PATH, state)
            telegram_push_text(config, red_alerts[0])
        except Exception:
            LOGGER.warning("Could not send a RED fault alert")
    alerts.extend(red_alerts)

    try:
        atomic_json(ALERTS_PATH, {"ts": utc_now(), "alerts": alerts, "actions": actions})
    except Exception:
        LOGGER.exception("Could not write hl_alerts.json")
    if alerts:
        LOGGER.warning("Monitor alerts: %s", "; ".join(alerts))

    actionable_alert_texts = {candidate["alert"] for candidate in agent_alerts}
    push_last = state.setdefault("push_last", {})
    if not isinstance(push_last, dict):
        push_last = state["push_last"] = {}
    if push_settings(config) is not None:
        for alert in alerts:
            if alert in actionable_alert_texts or alert in red_alerts:
                continue
            try:
                previous = float(push_last.get(alert, 0.0))
            except (TypeError, ValueError):
                previous = 0.0
            if now - previous >= 600:
                push_last[alert] = now
                atomic_json(STATE_PATH, state)
                telegram_push(config, alert)

    for candidate in agent_alerts:
        notify_agent(config, state, now, candidate)
    cutoff = now - 30 * 24 * 60 * 60
    cleaned_push_last = {}
    for key, value in push_last.items():
        try:
            if float(value) >= cutoff:
                cleaned_push_last[key] = float(value)
        except (TypeError, ValueError):
            continue
    state["push_last"] = cleaned_push_last
    github_last = state.get("github_last", {})
    if not isinstance(github_last, dict):
        github_last = {}
    state["github_last"] = {}
    for key, value in github_last.items():
        try:
            if float(value) >= cutoff:
                state["github_last"][key] = float(value)
        except (TypeError, ValueError):
            continue
    atomic_json(STATE_PATH, state)


def main():
    configure_logging()
    if not acquire_singleton():
        LOGGER.info("Another HL monitor instance is already running")
        return
    try:
        state = load_state()
    except Exception:
        LOGGER.exception("Could not load monitor state")
        state = {"auto_send_false_since": None, "action_last": {}, "action_history": [],
                 "github_last": {}, "push_last": {}}
    LOGGER.info("HL monitor started")
    while True:
        started = time.monotonic()
        try:
            monitor_cycle(state)
        except Exception:
            LOGGER.exception("Monitor cycle failed")
        elapsed = time.monotonic() - started
        time.sleep(max(1.0, 60.0 - elapsed))


if __name__ == "__main__":
    main()
