"""Testnet engine watchdog: pure checks that turn the status banner red. Stdlib only, no keys read or printed."""
import datetime as dt

SNAPSHOT_MAX_AGE = dt.timedelta(minutes=2)
CLOSE_RETRY_MAX_AGE = dt.timedelta(minutes=10)
BAD_SEND_STATES = {"SDK_UNAVAILABLE", "SENDER_NOT_CONFIGURED"}


def check_snapshot(snapshot, now):
    """Return an alert string if the exchange snapshot is stale or its spot read failed, else None."""
    created = dt.datetime.fromisoformat(snapshot["created_at"])
    if now - created > SNAPSHOT_MAX_AGE:
        return "exchange snapshot older than 2 minutes"
    if snapshot.get("spot_usdc_read_ok") is not True:
        return "exchange snapshot spot USDC read not ok"
    return None


def check_send_rows(rows):
    """Return one alert per send row that ended in SDK_UNAVAILABLE or a sender-not-configured class."""
    return [
        f"send returned {row['terminal_state']}"
        for row in rows
        if row["terminal_state"] in BAD_SEND_STATES
    ]


def check_close_retry(rows, now):
    """Return one alert per ENGINE_CLOSE_RETRY_REQUIRED row older than 10 minutes."""
    return [
        f"close retry row older than 10 minutes since {row['ts']}"
        for row in rows
        if row["terminal_state"] == "ENGINE_CLOSE_RETRY_REQUIRED"
        and now - dt.datetime.fromisoformat(row["ts"]) > CLOSE_RETRY_MAX_AGE
    ]


def check_env_names(present, required):
    """Return one alert per missing required env name. Names only, never values."""
    return [f"engine env missing name {name}" for name in sorted(required - set(present))]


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
