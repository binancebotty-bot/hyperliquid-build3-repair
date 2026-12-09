# Watchdog alerts

`watchdog_status.json` records observed health. `watchdog_notifications.json` records fault identities whose alert sender confirmed delivery. The command-line runner uses the existing environment-backed Telegram route, configured by `push_env` in `HL_LIVE_CONFIG_FILE` and the named environment variables. Missing configuration, a negative send result, or a send exception leaves the fault unconfirmed, so the next watchdog cycle retries it. A confirmed fault is sent once while it remains active; clearing it removes it from the confirmation ledger, so a later recurrence sends again.

Delivery is at least once. If a remote sender accepts an alert but its response is lost, or the process stops after delivery and before the local confirmation write, the retry can deliver a duplicate. Exactly-once delivery cannot be guaranteed across that boundary; senders should tolerate duplicate messages.
