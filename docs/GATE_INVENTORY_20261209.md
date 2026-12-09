# Gate inventory - every condition that can block, skip or alter an order

Method: literal decision/reason tokens extracted from `HL_Live_Copy_Service_Core.py` call sites, each line attributed by `git blame`; fire counts are exact cell matches across the four pre-reset archive CSVs (order_intents 1889, send_attempts 537, live_fills 186, reconciliation 17170).

## Summary

- distinct gates: **127** across 161 call sites
- fired at least once: **12**
- never fired, introduced by the bulk snapshot: **105** -> CANDIDATE
- never fired, introduced by a specific commit: **10** -> needs a rule check before deletion
- **117 of 127 gates were introduced by one commit**: 708eaa0dca (2026-12-07) "snapshot: live testnet working tree as running on 2026-12-07"
- if every CANDIDATE goes: **~1,676 lines** removed across 119 merged `if`-block regions (AST-measured span, estimate)

## KEEP (fired in production)

| gate | fires | file:line | introduced | date | commit subject |
|---|---:|---|---|---|---|
| `SYMBOL_UNAVAILABLE` | 1013 | HL_Live_Copy_Service_Core.py:2519 | 708eaa0dca | 2026-12-07 | fix: unreadable 24h notional fails loud; terminal-blocked fills handle |
| `ENTRY_ALLOWED` | 417 | HL_Live_Copy_Service_Core.py:2280 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `SEND_NOT_ATTEMPTED_NO_MANUAL_POSITION` | 323 | HL_Live_Copy_Service_Core.py:2530 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `EXIT_RECOVERY_REQUIRED` | 178 | HL_Live_Copy_Service_Core.py:6019 | 5772107c16 | 2026-12-07 | Close IOC retry: fall back to position mark when follower mid is missi |
| `EXIT_ALLOWED` | 129 | HL_Live_Copy_Service_Core.py:2280 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `FILLED_AWAITING_COPY_POLL` | 74 | HL_Live_Copy_Service_Core.py:1089 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `ORDER_FILLED` | 74 | HL_Live_Copy_Service_Core.py:6912 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `COPY_FILL_UNMATCHED` | 26 | HL_Live_Copy_Service_Core.py:2680 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `PENDING_CLOSE_DEFERRED` | 20 | HL_Live_Copy_Service_Core.py:9219 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `EXIT_RECOVERY_ACTIVE` | 11 | HL_Live_Copy_Service_Core.py:6796 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `SEND_BLOCKED_RISK` | 8 | HL_Live_Copy_Service_Core.py:2525 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `HELD_UNTIL_SENT` | 5 | HL_Live_Copy_Service_Core.py:9219 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |

## KEEP-PENDING RULE CHECK

| gate | fires | file:line | introduced | date | commit subject |
|---|---:|---|---|---|---|
| `CLOSE_RETRY_CONSUMED` | 0 | HL_Live_Copy_Service_Core.py:7359 | 6e96397863 | 2026-12-08 | Engine: consume superseded close-retry rows; watchdog ignores consumed |
| `CLOSE_RETRY_SENT` | 0 | HL_Live_Copy_Service_Core.py:12261 | e71374e9bd | 2026-12-07 | Timed close retry: retry-state eligibility, same-fill matching, end-to |
| `INTENT_NOT_SEND_ALLOWED` | 0 | HL_Live_Copy_Service_Core.py:12009 | bc597240c0 | 2026-12-09 | fix: unreadable 24h notional fails loud; terminal-blocked fills handle |
| `LEADER_HISTORY_GAP` | 0 | HL_Live_Copy_Service_Core.py:13325 | cbf4c4ff66 | 2026-12-08 | Report closed late entries and history gaps |
| `LIQUIDITY_READ_FAILURE` | 0 | HL_Live_Copy_Service_Core.py:12019 | bc597240c0 | 2026-12-09 | fix: unreadable 24h notional fails loud; terminal-blocked fills handle |
| `MANUAL_REVIEW_UNBOUNDED_REPLAY` | 0 | HL_Live_Copy_Service_Core.py:13325 | cbf4c4ff66 | 2026-12-08 | Report closed late entries and history gaps |
| `OWNERSHIP_GATE_FILL_BOOKING_BREACH` | 0 | HL_Live_Copy_Service_Core.py:10349 | 45a98655cc | 2026-12-08 | Per-leader ownership guard at fill booking; release pending-exit guard |
| `RELEASE_SEND_EXCEPTION` | 0 | HL_Live_Copy_Service_Core.py:9270 | c374af1f9a | 2026-12-08 | fix: release send exception leaves a visible RELEASE_SEND_EXCEPTION ro |
| `SEND_ABANDONED_BY_RESTART` | 0 | HL_Live_Copy_Service_Core.py:5672 | f49acffc3b | 2026-12-09 | fix: an abandoned send is booked as SEND_ABANDONED_BY_RESTART and repo |
| `SETTINGS_UNREADABLE` | 0 | HL_Live_Copy_Service_Core.py:6472 | 1367703998 | 2026-12-08 | fix: unreadable settings start CLOSES-ONLY instead of refusing to star |

## CANDIDATE

| gate | fires | file:line | introduced | date | commit subject |
|---|---:|---|---|---|---|
| `ADD_ALLOWED` | 0 | HL_Live_Copy_Service_Core.py:2280 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `ALERT_ONLY_ENTRIES_PROCEED` | 0 | HL_Live_Copy_Service_Core.py:12799 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `ARCHIVED_STALE_RESIDUAL_ACTIVE_MANUAL_MATCHES_EXCHANGE` | 0 | HL_Live_Copy_Service_Core.py:14818 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `BELOW_SYMBOL_MIN_EXCEEDS_COPY_NOTIONAL` | 0 | HL_Live_Copy_Service_Core.py:1117 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `BELOW_SYMBOL_MIN_EXCEEDS_MAX_ORDER` | 0 | HL_Live_Copy_Service_Core.py:1115 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `BLOCKED_DUPLICATE_DEDUPE_STORE` | 0 | HL_Live_Copy_Service_Core.py:12513 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `BLOCKED_NO_TERMINAL_RECORDED` | 0 | HL_Live_Copy_Service_Core.py:12590 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `BLOCKED_PROCESS_EXCEPTION` | 0 | HL_Live_Copy_Service_Core.py:12418 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `BLOCKED_SEND_UNCLASSIFIED` | 0 | HL_Live_Copy_Service_Core.py:12216 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `CATCHUP_NET_ZERO` | 0 | HL_Live_Copy_Service_Core.py:13381 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `CLOSE_FAULT` | 0 | HL_Live_Copy_Service_Core.py:7664 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `COPY_ACCOUNT_BASELINE` | 0 | HL_Live_Copy_Service_Core.py:13030 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `COPY_ACCOUNT_BASELINED` | 0 | HL_Live_Copy_Service_Core.py:13030 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `CRITICAL_CLOSE_RESTING_TOO_LONG` | 0 | HL_Live_Copy_Service_Core.py:7664 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `DUST_BELOW_MIN_NOTIONAL` | 0 | HL_Live_Copy_Service_Core.py:1113 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `ENGINE_CLOSE_RETRY_REQUIRED` | 0 | HL_Live_Copy_Service_Core.py:12049 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `ENTRY_ADD_RATE_LIMIT_RECOVERY_EXPIRED` | 0 | HL_Live_Copy_Service_Core.py:6845 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `ENTRY_ADD_RATE_LIMIT_RECOVERY_FAILED` | 0 | HL_Live_Copy_Service_Core.py:6949 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `ENTRY_ADD_RECOVERY_RESTING_AWAITING_COPY_POLL` | 0 | HL_Live_Copy_Service_Core.py:6912 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `ENTRY_BLOCKED_` | 0 | HL_Live_Copy_Service_Core.py:12136 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `ENTRY_BLOCKED_RISK` | 0 | HL_Live_Copy_Service_Core.py:12159 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `ENTRY_FILLED_AFTER_LEADER_REDUCED` | 0 | HL_Live_Copy_Service_Core.py:7843 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `ENTRY_RECOVERY_SAFETY_BLOCK` | 0 | HL_Live_Copy_Service_Core.py:6866 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `EXCHANGE_FLAT` | 0 | HL_Live_Copy_Service_Core.py:14820 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `EXCHANGE_MANUAL_NET_MATCH` | 0 | HL_Live_Copy_Service_Core.py:11344 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `EXCHANGE_RECON` | 0 | HL_Live_Copy_Service_Core.py:11317 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `EXIT_RECOVERY_QUEUE_FAILED` | 0 | HL_Live_Copy_Service_Core.py:6810 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `FILL_PENDING_QUEUED` | 0 | HL_Live_Copy_Service_Core.py:11731 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `FILL_PENDING_STUCK` | 0 | HL_Live_Copy_Service_Core.py:11761 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `GATE_WOULD_BLOCK` | 0 | HL_Live_Copy_Service_Core.py:12799 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `HELD_PAST_LIMIT_RETRYING` | 0 | HL_Live_Copy_Service_Core.py:12656 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `HELD_WITH_MERGED_HEAD` | 0 | HL_Live_Copy_Service_Core.py:12320 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `HOLD_EXCESS` | 0 | HL_Live_Copy_Service_Core.py:7211 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `INVALID_WIRE_SIZE` | 0 | HL_Live_Copy_Service_Core.py:1123 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `KNOWN_EXTERNAL_POSITION_LEFT_ALONE` | 0 | HL_Live_Copy_Service_Core.py:11337 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `LEDGER_EXCHANGE_NET_MISMATCH` | 0 | HL_Live_Copy_Service_Core.py:11342 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `LEDGER_FILL_ADOPTED` | 0 | HL_Live_Copy_Service_Core.py:15292 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `LEDGER_REDUCED_BY_LIQUIDATION` | 0 | HL_Live_Copy_Service_Core.py:10864 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `LEDGER_REPAIR_PROVEN_BY_ENGINE_ORDER_FILLS` | 0 | HL_Live_Copy_Service_Core.py:15115 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `LEDGER_REPAIR_PROVEN_EXCHANGE_FLAT` | 0 | HL_Live_Copy_Service_Core.py:7395 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `LIQUIDATION_APPLIED` | 0 | HL_Live_Copy_Service_Core.py:10864 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `LIQUIDATION_NOT_APPLIED` | 0 | HL_Live_Copy_Service_Core.py:10832 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `MANUAL_EXIT_RECOVERY_REQUIRED` | 0 | HL_Live_Copy_Service_Core.py:2408 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `MANUAL_REQUIRED_ONLY_IF_UNSAFE` | 0 | HL_Live_Copy_Service_Core.py:12159 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `MANUAL_REVIEW` | 0 | HL_Live_Copy_Service_Core.py:7528 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `MANUAL_REVIEW_CANCEL_RESTING_ENTRY_ON_STOP` | 0 | HL_Live_Copy_Service_Core.py:5799 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `MANUAL_REVIEW_LEDGER_REPAIR` | 0 | HL_Live_Copy_Service_Core.py:15115 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `MANUAL_REVIEW_LIQUIDATION` | 0 | HL_Live_Copy_Service_Core.py:10832 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `MANUAL_REVIEW_RECONCILE_ENTRY_LEADER_ALREADY_REDUCED` | 0 | HL_Live_Copy_Service_Core.py:7843 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `MARGIN_MODE_SET` | 0 | HL_Live_Copy_Service_Core.py:5394 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `MARGIN_MODE_UNSET` | 0 | HL_Live_Copy_Service_Core.py:5394 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `MASTER_REAL_ORDERS_OFF` | 0 | HL_Live_Copy_Service_Core.py:12080 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `MERGED_INTO_HEAD_COPY` | 0 | HL_Live_Copy_Service_Core.py:12381 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `MISSED_ENTRY_ALREADY_RESTING` | 0 | HL_Live_Copy_Service_Core.py:6104 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `MISSED_ENTRY_LEADER_ALREADY_CLOSED` | 0 | HL_Live_Copy_Service_Core.py:12341 | 092c6d8fc5 | 2026-12-07 | Fix duplicate late-closed reconciliation rows |
| `MISSED_ENTRY_LEADER_ALREADY_REDUCED` | 0 | HL_Live_Copy_Service_Core.py:12029 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `NO_ACTION_CATCHUP_NET_ZERO` | 0 | HL_Live_Copy_Service_Core.py:13381 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `NO_ACTION_LEADER_ALREADY_FLAT` | 0 | HL_Live_Copy_Service_Core.py:12355 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `NO_ACTION_ORPHAN_ADOPTED` | 0 | HL_Live_Copy_Service_Core.py:5734 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `NO_ACTION_STANDING_CLOSE_REPLACED` | 0 | HL_Live_Copy_Service_Core.py:6625 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `NO_MANUAL_POSITION_TO_CLOSE` | 0 | HL_Live_Copy_Service_Core.py:2272 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `NO_SEND_BEFORE_LIVE_START` | 0 | HL_Live_Copy_Service_Core.py:12557 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `NO_SEND_CLOSE_AT_TARGET` | 0 | HL_Live_Copy_Service_Core.py:12131 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `NO_SEPARATE_ORDER_CARRIED_BY_HEAD` | 0 | HL_Live_Copy_Service_Core.py:12381 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `NO_STANDING_CLOSE` | 0 | HL_Live_Copy_Service_Core.py:6762 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `OID_HARD_MATCH` | 0 | HL_Live_Copy_Service_Core.py:10431 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `OPEN_UNTIL_RESTING_FILLS` | 0 | HL_Live_Copy_Service_Core.py:6101 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `OPERATOR_ADOPT_OID` | 0 | HL_Live_Copy_Service_Core.py:15266 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `ORPHAN_ORDER_ADOPTED` | 0 | HL_Live_Copy_Service_Core.py:5734 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `OWED_UNTIL_FLAT` | 0 | HL_Live_Copy_Service_Core.py:7211 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `PENDING_CLOSE_TOO_OLD` | 0 | HL_Live_Copy_Service_Core.py:7528 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `PERP_INDEX_MAPPING_UNVERIFIED` | 0 | HL_Live_Copy_Service_Core.py:9512 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `PRE_CUTOVER_NOT_SENT` | 0 | HL_Live_Copy_Service_Core.py:12557 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `PRICE_SANITY_REJECTED` | 0 | HL_Live_Copy_Service_Core.py:1125 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `QUEUED_NOT_LOST` | 0 | HL_Live_Copy_Service_Core.py:11731 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `REDUCE_ALLOWED` | 0 | HL_Live_Copy_Service_Core.py:2280 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `REPLAY_DEFERRED_PAST_LIMIT_ALERT` | 0 | HL_Live_Copy_Service_Core.py:12656 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `REPLAY_DEFERRED_PROCESS_EXCEPTION` | 0 | HL_Live_Copy_Service_Core.py:12404 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `REPLAY_DEFERRED_TRUTH_UNREADABLE` | 0 | HL_Live_Copy_Service_Core.py:12624 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `RESTING_ENTRY_CANCEL_FAILED` | 0 | HL_Live_Copy_Service_Core.py:5799 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `RESTING_ENTRY_FILLED_AFTER_LEADER_REDUCED` | 0 | HL_Live_Copy_Service_Core.py:13295 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `RESTING_ENTRY_FILL_UNVERIFIED` | 0 | HL_Live_Copy_Service_Core.py:12711 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `RESTING_ENTRY_GAP` | 0 | HL_Live_Copy_Service_Core.py:6101 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `RETRY_WHEN_READABLE` | 0 | HL_Live_Copy_Service_Core.py:12624 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `SCOPE_SWEEP_FAILING` | 0 | HL_Live_Copy_Service_Core.py:12946 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `SDK_UNAVAILABLE` | 0 | HL_Live_Copy_Service_Core.py:12052 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `SENDER_KEY_NOT_VALID` | 0 | HL_Live_Copy_Service_Core.py:12040 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `SENDER_KEY_NOT_VALID_ON_FOLLOWER_NETWORK` | 0 | HL_Live_Copy_Service_Core.py:1091 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `SEND_ALLOWED` | 0 | HL_Live_Copy_Service_Core.py:2280 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `SEND_NOT_ATTEMPTED_CLOSE_AT_TARGET` | 0 | HL_Live_Copy_Service_Core.py:12131 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `SEND_NOT_ATTEMPTED_RISK_BLOCKED` | 0 | HL_Live_Copy_Service_Core.py:1109 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `SEND_NOT_ATTEMPTED_SDK_UNAVAILABLE` | 0 | HL_Live_Copy_Service_Core.py:1107 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `SERVICE_CREATED_UNLEDGERED` | 0 | HL_Live_Copy_Service_Core.py:11303 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `SPOT_MARKET_SKIPPED` | 0 | HL_Live_Copy_Service_Core.py:1085 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `STANDING_CLOSE_CANCELLED` | 0 | HL_Live_Copy_Service_Core.py:5955 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `STANDING_CLOSE_CANCELLED_BY_GUARD` | 0 | HL_Live_Copy_Service_Core.py:5955 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `STANDING_CLOSE_CANCEL_FAILED_CLOSE_CONTINUES` | 0 | HL_Live_Copy_Service_Core.py:6614 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `STANDING_CLOSE_NOT_PLACED` | 0 | HL_Live_Copy_Service_Core.py:6762 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `SYMBOL_CACHE_MISS_NEEDS_REFRESH` | 0 | HL_Live_Copy_Service_Core.py:1119 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `UNKNOWN` | 0 | HL_Live_Copy_Service_Core.py:12186 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `UNKNOWN_LIFECYCLE` | 0 | HL_Live_Copy_Service_Core.py:12159 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `UNRECORDED_SEND_BLOCK` | 0 | HL_Live_Copy_Service_Core.py:12590 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `UNRESOLVED` | 0 | HL_Live_Copy_Service_Core.py:4868 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `UNSUPPORTED_SYMBOL_OR_METADATA` | 0 | HL_Live_Copy_Service_Core.py:1087 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
| `WORKER_STUCK_SEE_STUCK_THREADS_FILE` | 0 | HL_Live_Copy_Service_Core.py:11761 | 708eaa0dca | 2026-12-07 | snapshot: live testnet working tree as running on 20261207 (exact byte |
