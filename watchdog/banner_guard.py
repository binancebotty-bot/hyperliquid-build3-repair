"""Fail-safe wrapper the UI calls. The watchdog must never crash the UI: any failure turns the health cell red."""


def apply_guarded_health(banner, status, now):
    try:
        from engine_watchdog import apply_banner_health
        apply_banner_health(banner, status, now)
    except Exception as exc:
        banner["health"] = {"level": "red", "text": f"Watchdog unavailable: {type(exc).__name__}"}
