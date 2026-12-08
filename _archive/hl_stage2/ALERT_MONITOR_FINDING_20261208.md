# ALERT — monitor-level finding: sender and dedup EXIST (PARTIAL), not a total gap

Supersedes the earlier framing in `test/alert-telegram-dedup-20261208` (47fb2ca), which concluded "no sender
anywhere". That conclusion was scoped to the hyperliquid-build3-repair repository and was wrong as a statement about
the running system.

## Where the sender actually is

`C:/Users/wigmore/trading_stack/_tools/hl_monitor.py` — **not in git**, running live as **PID 33320** (pythonw,
started 2026-12-07 22:36). The file was copied read-only into this worktree as `vendor_hl_monitor.py`,
byte-identical: sha256 `e6c01fcb20152ce01d0e2ad36a289585…`, 43,080 bytes.

Relevant functions, as read from the live file:

- `push_settings(config)` — reads `config["push_env"]` names (defaults `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID`),
  returns `None` when either is missing. **This is the current live condition: env is not set, so nothing is sent.**
- `telegram_push_text(config, message)` — POSTs to `api.telegram.org/bot<token>/sendMessage`, returns `True` on 2xx,
  `False` on exception, `None` when unconfigured. Never logs the URL (which contains the token).
- `collect_red_faults(config, state)` — builds the fault map from `live_integrity_status.json` rows whose state is
  `ACTIVE_RED`.
- `process_red_faults(config, state)` — the dedup core:
  - `state["red_sent"] = previous & current` — a fault that is no longer red is dropped, i.e. **re-armed**;
  - `new_faults = current - previous` — only unseen faults are pushed;
  - the key is appended to `red_sent` **only when `telegram_push_text` returns `True`**, then persisted via
    `atomic_json`, so a failed send is retried on the next cycle rather than being silently swallowed.

So the rule's mechanism — one alert per fault, suppressed until clear, re-alerting after clear — is implemented and
sane. What is missing is the environment.

## What the test proves (stub sink, no network)

`test_alert_monitor_dedup.py`, run against the vendored copy: **TOTAL=10 FAILED=0**.

| Check | Result |
|---|---|
| M0a absent env ⇒ `push_settings` is None, no send attempted | PASS |
| M0b present env ⇒ returns the token/chat pair | PASS |
| M0c `push_env` renames are honoured (defaults not wrongly read) | PASS |
| M1 first evaluation with 2 red faults ⇒ 2 alerts | PASS |
| M2 three further cycles of the same faults ⇒ no further alerts | PASS |
| M3 a cleared fault is dropped from `red_sent`, and does not re-alert by itself | PASS |
| M4 that fault returning after a clear alerts exactly once more | PASS |
| M5 a FAILED send is not recorded, and is retried next cycle | PASS |
| M6 a successful send is persisted to the state file | PASS |

## Burst-on-first-send risk (the operational hazard)

`red_sent` in the live state file is currently `[]` (state file `hl_monitor_state.json`, modified 2026-12-08 22:04).
Dedup only suppresses faults already recorded there. Therefore **the first cycle after the environment variables are
supplied will send one message per currently-red fault at once** — M1 demonstrates exactly this with two faults. If
the live status file holds many red rows at that moment, that is a burst of messages, not one summary.

Mitigation options for the operator, none of which I have applied:
1. Enable env during a quiet window when the integrity status has no ACTIVE_RED rows.
2. Pre-seed `red_sent` with the currently-red keys to suppress the initial burst deliberately.
3. Accept the burst as a one-off first notification.

Enabling the env is the Boss's action; I have not touched the live process, the live state file, or the env.

## Classification

**PARTIAL** — sender and per-fault dedup exist in the monitor and are now proven under a stub, but the live path is
untested (env absent) and the once-per-fault rule has never actually reached Telegram. Not a total gap; not covered.

## Fix shape (for whoever lands it)

1. Supply `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in the monitor's environment (Boss).
2. Decide the burst question above before the first cycle.
3. Prove one real message end-to-end (the only step that cannot be stubbed) and record the message id.
