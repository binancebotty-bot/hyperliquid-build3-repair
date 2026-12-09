"""Testnet engine watchdog: pure checks that turn the status banner red. Stdlib only, no keys read or printed.

Malformed input never raises: it returns a red alert, so the banner turns red instead of the watchdog dying.
"""
import datetime as dt
import hashlib
import json

SNAPSHOT_MAX_AGE = dt.timedelta(minutes=2)
CLOSE_RETRY_MAX_AGE = dt.timedelta(minutes=10)
CLOSE_RETRY_FUTURE_SKEW = dt.timedelta(seconds=5)  # a stamp ahead of now by more than this is a clock fault
BAD_SEND_STATES = {"SDK_UNAVAILABLE", "SENDER_NOT_CONFIGURED"}


def _row_identity(row):
    intent_id = str(row.get("intent_id") or "").strip() if isinstance(row, dict) else ""
    if intent_id:
        return intent_id
    stable_row = json.dumps(row, sort_keys=True, separators=(",", ":"), default=str)
    return "row-" + hashlib.sha256(stable_row.encode("utf-8")).hexdigest()[:16]


def _parse_utc(value):
    """Parse an ISO timestamp that must carry a timezone; raise ValueError otherwise."""
    parsed = dt.datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("naive timestamp")
    return parsed


def check_snapshot(snapshot, now):
    """Return an alert string if the exchange snapshot is stale, unreadable or its spot read failed, else None."""
    try:
        created = _parse_utc(snapshot["created_at"])
    except (KeyError, TypeError, ValueError):
        return "exchange snapshot created_at missing or unparseable"
    if created > now:
        return "exchange snapshot created_at is in the future"
    if now - created > SNAPSHOT_MAX_AGE:
        return "exchange snapshot older than 2 minutes"
    if snapshot.get("spot_usdc_read_ok") is not True:
        return "exchange snapshot spot USDC read not ok"
    return None


def check_send_rows(rows):
    """Return one alert per send row that ended in SDK_UNAVAILABLE, a sender-not-configured class, or has no state."""
    alerts = []
    for row in rows:
        state = row.get("terminal_state") if isinstance(row, dict) else None
        identity = _row_identity(row)
        if state is None:
            alerts.append(f"send row {identity} missing terminal_state")
        elif state in BAD_SEND_STATES:
            alerts.append(f"send row {identity} returned {state}")
    return alerts


def check_close_retry(rows, now):
    """Return one alert per ENGINE_CLOSE_RETRY_REQUIRED row older than 10 minutes, or whose timestamp is unreadable."""
    alerts = []
    rows = list(rows)
    consumed = {
        str(row.get("intent_id") or "").strip()
        for row in rows if isinstance(row, dict)
        and (row.get("action") == "CLOSE_RETRY_CONSUMED"
             or row.get("terminal_state") == "CLOSE_RETRY_CONSUMED")
    }
    for row in rows:
        if not isinstance(row, dict) or row.get("terminal_state") != "ENGINE_CLOSE_RETRY_REQUIRED":
            continue
        identity = _row_identity(row)
        if str(row.get("intent_id") or "").strip() in consumed:
            continue
        timestamp = row.get("ts")
        try:
            stamped = _parse_utc(timestamp)
        except (TypeError, ValueError):
            timestamp = row.get("created_at")
            try:
                stamped = _parse_utc(timestamp)
            except (TypeError, ValueError):
                alerts.append(f"close retry row has missing or unparseable ts ({identity})")
                continue
        if stamped - now > CLOSE_RETRY_FUTURE_SKEW:
            alerts.append(f"close retry {identity} timestamp is in the future: {timestamp}")
            continue
        if now - stamped > CLOSE_RETRY_MAX_AGE:
            alerts.append(f"unconsumed close retries (fix B pending): {identity} older than 10 minutes since {timestamp}")
    return alerts


def check_env_names(present, required):
    """Return one alert per missing required env name. Names only, never values."""
    return [f"engine env missing name {name}" for name in sorted(required - set(present))]


def build_status(alerts, now):
    """Status written to watchdog_status.json. A non-list alerts value is itself a red alert, never green."""
    if not isinstance(alerts, list):
        alerts = [f"watchdog alerts malformed: {type(alerts).__name__}"]
    return {"state": "RED" if alerts else "GREEN", "alerts": alerts, "written_at": now.isoformat()}


def banner_state(status, now):
    """Banner input. A missing, malformed, stale, future-dated or red status is RED; only a fresh GREEN passes."""
    if now.tzinfo is None or not isinstance(status, dict) or status.get("state") != "GREEN":
        return "RED"
    if not isinstance(status.get("alerts"), list):
        return "RED"
    try:
        written = _parse_utc(status["written_at"])
    except (KeyError, TypeError, ValueError):
        return "RED"
    age = now - written
    return "GREEN" if dt.timedelta(0) <= age <= SNAPSHOT_MAX_AGE else "RED"


def apply_banner_health(banner, status, now):
    """Set banner["health"] to red when the watchdog status is not a fresh GREEN. Leaves a GREEN banner alone."""
    override = banner_health_override(status, now)
    if override is not None:
        banner["health"] = override


def banner_health_override(status, now):
    """Health cell override for the banner: None when GREEN, else a red health with the reason."""
    if banner_state(status, now) == "GREEN":
        return None
    alerts = status.get("alerts") if isinstance(status, dict) else None
    reason = alerts[0] if isinstance(alerts, list) and alerts else "watchdog status missing, malformed or stale"
    return {"level": "red", "text": f"Watchdog RED: {reason}"}


def check_all(snapshot, send_rows, close_retry_rows, env_names, required_env, now):
    """Return all alert strings. An empty list means the banner stays green."""
    alerts = []
    snap_alert = check_snapshot(snapshot, now)
    if snap_alert:
        alerts.append(snap_alert)
    alerts += check_send_rows(send_rows)
    alerts += check_close_retry(close_retry_rows, now)
    alerts += check_env_names(env_names, required_env)
    return alerts
