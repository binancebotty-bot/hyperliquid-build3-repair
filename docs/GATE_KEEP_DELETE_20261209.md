| gate | fires | invariant / ruling | verdict |
|---|---:|---|---|
| `SYMBOL_UNAVAILABLE` | 1013 | R13 named skip: coin not on follower network | **KEEP (veto)** |
| `ENTRY_ALLOWED` | 417 | R13 scope: decision after all gates | **KEEP (veto)** |
| `SEND_NOT_ATTEMPTED_NO_MANUAL_POSITION` | 323 | R9 sleeve ownership | **KEEP (veto)** |
| `EXIT_RECOVERY_REQUIRED` | 178 | R5 closes never blocked | **KEEP (veto)** |
| `EXIT_ALLOWED` | 129 | R5 closes never blocked | **KEEP (veto)** |
| `FILLED_AWAITING_COPY_POLL` | 74 | R21 replay | **KEEP (veto)** |
| `ORDER_FILLED` | 74 | R21 replay | **KEEP (veto)** |
| `COPY_FILL_UNMATCHED` | 26 | R21 replay | **KEEP (veto)** |
| `PENDING_CLOSE_DEFERRED` | 20 | R5 closes never blocked | **KEEP (veto)** |
| `EXIT_RECOVERY_ACTIVE` | 11 | R5 closes never blocked | **KEEP (veto)** |
| `SEND_BLOCKED_RISK` | 8 | R23 no mainnet / risk | **KEEP (veto)** |
| `HELD_UNTIL_SENT` | 5 | R21 replay: every fill ends terminal | **KEEP (veto)** |
| `ADD_ALLOWED` | 0 | R13 scope | **KEEP (veto)** |
| `ALERT_ONLY_ENTRIES_PROCEED` | 0 | R21 replay: alert, never block entries | **KEEP (veto)** |
| `ARCHIVED_STALE_RESIDUAL_ACTIVE_MANUAL_MATCHES_EXCHANGE` | 0 | none - nothing names it | **DELETE** |
| `BELOW_SYMBOL_MIN_EXCEEDS_COPY_NOTIONAL` | 0 | R21 named skip | **KEEP (veto)** |
| `BELOW_SYMBOL_MIN_EXCEEDS_MAX_ORDER` | 0 | R21 named skip | **KEEP (veto)** |
| `BLOCKED_DUPLICATE_DEDUPE_STORE` | 0 | BOOKING: duplicate fill guard prevents a double-send | **KEEP (booking)** |
| `BLOCKED_NO_TERMINAL_RECORDED` | 0 | BOOKING: an unrecorded send block is booked | **KEEP (booking)** |
| `BLOCKED_PROCESS_EXCEPTION` | 0 | BOOKING: an exception is always booked | **KEEP (booking)** |
| `BLOCKED_SEND_UNCLASSIFIED` | 0 | BOOKING: loud-failure fallback when a send cannot be classified | **KEEP (booking)** |
| `CATCHUP_NET_ZERO` | 0 | none - nothing names it | **DELETE** |
| `CLOSE_FAULT` | 0 | R5 closes never blocked | **KEEP (veto)** |
| `CLOSE_RETRY_CONSUMED` | 0 | R5 closes never blocked | **KEEP (veto)** |
| `CLOSE_RETRY_SENT` | 0 | R5 closes never blocked | **KEEP (veto)** |
| `COPY_ACCOUNT_BASELINE` | 0 | BOOKING: baseline of pre-existing follower fills | **KEEP (booking)** |
| `COPY_ACCOUNT_BASELINED` | 0 | none - nothing names it | **DELETE** |
| `CRITICAL_CLOSE_RESTING_TOO_LONG` | 0 | R8 refused close rests at leader price | **KEEP (veto)** |
| `DUST_BELOW_MIN_NOTIONAL` | 0 | R19 dust rule | **KEEP (veto)** |
| `ENGINE_CLOSE_RETRY_REQUIRED` | 0 | R5 closes never blocked | **KEEP (veto)** |
| `ENTRY_ADD_RATE_LIMIT_RECOVERY_EXPIRED` | 0 | none - nothing names it | **DELETE** |
| `ENTRY_ADD_RATE_LIMIT_RECOVERY_FAILED` | 0 | none - nothing names it | **DELETE** |
| `ENTRY_ADD_RECOVERY_RESTING_AWAITING_COPY_POLL` | 0 | none - nothing names it | **DELETE** |
| `ENTRY_BLOCKED_` | 0 | none - nothing names it | **DELETE** |
| `ENTRY_BLOCKED_RISK` | 0 | R23 no mainnet / risk | **KEEP (veto)** |
| `ENTRY_FILLED_AFTER_LEADER_REDUCED` | 0 | none - nothing names it | **DELETE** |
| `ENTRY_RECOVERY_SAFETY_BLOCK` | 0 | none - nothing names it | **DELETE** |
| `EXCHANGE_FLAT` | 0 | none - nothing names it | **DELETE** |
| `EXCHANGE_MANUAL_NET_MATCH` | 0 | none - nothing names it | **DELETE** |
| `EXCHANGE_RECON` | 0 | none - nothing names it | **DELETE** |
| `EXIT_RECOVERY_QUEUE_FAILED` | 0 | none - nothing names it | **DELETE** |
| `FILL_PENDING_QUEUED` | 0 | none - nothing names it | **DELETE** |
| `FILL_PENDING_STUCK` | 0 | none - nothing names it | **DELETE** |
| `GATE_WOULD_BLOCK` | 0 | none - nothing names it | **DELETE** |
| `HELD_PAST_LIMIT_RETRYING` | 0 | none - nothing names it | **DELETE** |
| `HELD_WITH_MERGED_HEAD` | 0 | none - nothing names it | **DELETE** |
| `HOLD_EXCESS` | 0 | none - nothing names it | **DELETE** |
| `INTENT_NOT_SEND_ALLOWED` | 0 | none - nothing names it | **DELETE** |
| `INVALID_WIRE_SIZE` | 0 | none - nothing names it | **DELETE** |
| `KNOWN_EXTERNAL_POSITION_LEFT_ALONE` | 0 | none - nothing names it | **DELETE** |
| `LEADER_HISTORY_GAP` | 0 | none - nothing names it | **DELETE** |
| `LEDGER_EXCHANGE_NET_MISMATCH` | 0 | none - nothing names it | **DELETE** |
| `LEDGER_FILL_ADOPTED` | 0 | none - nothing names it | **DELETE** |
| `LEDGER_REDUCED_BY_LIQUIDATION` | 0 | none - nothing names it | **DELETE** |
| `LEDGER_REPAIR_PROVEN_BY_ENGINE_ORDER_FILLS` | 0 | none - nothing names it | **DELETE** |
| `LEDGER_REPAIR_PROVEN_EXCHANGE_FLAT` | 0 | none - nothing names it | **DELETE** |
| `LIQUIDATION_APPLIED` | 0 | none - nothing names it | **DELETE** |
| `LIQUIDATION_NOT_APPLIED` | 0 | none - nothing names it | **DELETE** |
| `LIQUIDITY_READ_FAILURE` | 0 | none - nothing names it | **DELETE** |
| `MANUAL_EXIT_RECOVERY_REQUIRED` | 0 | R5 closes never blocked | **KEEP (veto)** |
| `MANUAL_REQUIRED_ONLY_IF_UNSAFE` | 0 | none - nothing names it | **DELETE** |
| `MANUAL_REVIEW` | 0 | none - nothing names it | **DELETE** |
| `MANUAL_REVIEW_CANCEL_RESTING_ENTRY_ON_STOP` | 0 | none - nothing names it | **DELETE** |
| `MANUAL_REVIEW_LEDGER_REPAIR` | 0 | none - nothing names it | **DELETE** |
| `MANUAL_REVIEW_LIQUIDATION` | 0 | none - nothing names it | **DELETE** |
| `MANUAL_REVIEW_RECONCILE_ENTRY_LEADER_ALREADY_REDUCED` | 0 | none - nothing names it | **DELETE** |
| `MANUAL_REVIEW_UNBOUNDED_REPLAY` | 0 | none - nothing names it | **DELETE** |
| `MARGIN_MODE_SET` | 0 | none - nothing names it | **DELETE** |
| `MARGIN_MODE_UNSET` | 0 | none - nothing names it | **DELETE** |
| `MASTER_REAL_ORDERS_OFF` | 0 | none - nothing names it | **DELETE** |
| `MERGED_INTO_HEAD_COPY` | 0 | none - nothing names it | **DELETE** |
| `MISSED_ENTRY_ALREADY_RESTING` | 0 | none - nothing names it | **DELETE** |
| `MISSED_ENTRY_LEADER_ALREADY_CLOSED` | 0 | R15 missed entry: rest at leader price | **KEEP (veto)** |
| `MISSED_ENTRY_LEADER_ALREADY_REDUCED` | 0 | none - nothing names it | **DELETE** |
| `NO_ACTION_CATCHUP_NET_ZERO` | 0 | none - nothing names it | **DELETE** |
| `NO_ACTION_LEADER_ALREADY_FLAT` | 0 | none - nothing names it | **DELETE** |
| `NO_ACTION_ORPHAN_ADOPTED` | 0 | none - nothing names it | **DELETE** |
| `NO_ACTION_STANDING_CLOSE_REPLACED` | 0 | none - nothing names it | **DELETE** |
| `NO_MANUAL_POSITION_TO_CLOSE` | 0 | none - nothing names it | **DELETE** |
| `NO_SEND_BEFORE_LIVE_START` | 0 | none - nothing names it | **DELETE** |
| `NO_SEND_CLOSE_AT_TARGET` | 0 | none - nothing names it | **DELETE** |
| `NO_SEPARATE_ORDER_CARRIED_BY_HEAD` | 0 | none - nothing names it | **DELETE** |
| `NO_STANDING_CLOSE` | 0 | none - nothing names it | **DELETE** |
| `OID_HARD_MATCH` | 0 | none - nothing names it | **DELETE** |
| `OPEN_UNTIL_RESTING_FILLS` | 0 | none - nothing names it | **DELETE** |
| `OPERATOR_ADOPT_OID` | 0 | none - nothing names it | **DELETE** |
| `ORPHAN_ORDER_ADOPTED` | 0 | none - nothing names it | **DELETE** |
| `OWED_UNTIL_FLAT` | 0 | none - nothing names it | **DELETE** |
| `OWNERSHIP_GATE_FILL_BOOKING_BREACH` | 0 | none - nothing names it | **DELETE** |
| `PENDING_CLOSE_TOO_OLD` | 0 | none - nothing names it | **DELETE** |
| `PERP_INDEX_MAPPING_UNVERIFIED` | 0 | none - nothing names it | **DELETE** |
| `PRE_CUTOVER_NOT_SENT` | 0 | none - nothing names it | **DELETE** |
| `PRICE_SANITY_REJECTED` | 0 | none - nothing names it | **DELETE** |
| `QUEUED_NOT_LOST` | 0 | none - nothing names it | **DELETE** |
| `REDUCE_ALLOWED` | 0 | R6 close beats entry | **KEEP (veto)** |
| `RELEASE_SEND_EXCEPTION` | 0 | none - nothing names it | **DELETE** |
| `REPLAY_DEFERRED_PAST_LIMIT_ALERT` | 0 | none - nothing names it | **DELETE** |
| `REPLAY_DEFERRED_PROCESS_EXCEPTION` | 0 | none - nothing names it | **DELETE** |
| `REPLAY_DEFERRED_TRUTH_UNREADABLE` | 0 | none - nothing names it | **DELETE** |
| `RESTING_ENTRY_CANCEL_FAILED` | 0 | none - nothing names it | **DELETE** |
| `RESTING_ENTRY_FILLED_AFTER_LEADER_REDUCED` | 0 | none - nothing names it | **DELETE** |
| `RESTING_ENTRY_FILL_UNVERIFIED` | 0 | none - nothing names it | **DELETE** |
| `RESTING_ENTRY_GAP` | 0 | none - nothing names it | **DELETE** |
| `RETRY_WHEN_READABLE` | 0 | none - nothing names it | **DELETE** |
| `SCOPE_SWEEP_FAILING` | 0 | none - nothing names it | **DELETE** |
| `SDK_UNAVAILABLE` | 0 | none - nothing names it | **DELETE** |
| `SENDER_KEY_NOT_VALID` | 0 | none - nothing names it | **DELETE** |
| `SENDER_KEY_NOT_VALID_ON_FOLLOWER_NETWORK` | 0 | none - nothing names it | **DELETE** |
| `SEND_ABANDONED_BY_RESTART` | 0 | none - nothing names it | **DELETE** |
| `SEND_ALLOWED` | 0 | R13 scope | **KEEP (veto)** |
| `SEND_NOT_ATTEMPTED_CLOSE_AT_TARGET` | 0 | none - nothing names it | **DELETE** |
| `SEND_NOT_ATTEMPTED_RISK_BLOCKED` | 0 | none - nothing names it | **DELETE** |
| `SEND_NOT_ATTEMPTED_SDK_UNAVAILABLE` | 0 | none - nothing names it | **DELETE** |
| `SERVICE_CREATED_UNLEDGERED` | 0 | none - nothing names it | **DELETE** |
| `SETTINGS_UNREADABLE` | 0 | none - nothing names it | **DELETE** |
| `SPOT_MARKET_SKIPPED` | 0 | none - nothing names it | **DELETE** |
| `STANDING_CLOSE_CANCELLED` | 0 | none - nothing names it | **DELETE** |
| `STANDING_CLOSE_CANCELLED_BY_GUARD` | 0 | none - nothing names it | **DELETE** |
| `STANDING_CLOSE_CANCEL_FAILED_CLOSE_CONTINUES` | 0 | none - nothing names it | **DELETE** |
| `STANDING_CLOSE_NOT_PLACED` | 0 | none - nothing names it | **DELETE** |
| `SYMBOL_CACHE_MISS_NEEDS_REFRESH` | 0 | none - nothing names it | **DELETE** |
| `UNKNOWN` | 0 | none - nothing names it | **DELETE** |
| `UNKNOWN_LIFECYCLE` | 0 | none - nothing names it | **DELETE** |
| `UNRECORDED_SEND_BLOCK` | 0 | none - nothing names it | **DELETE** |
| `UNRESOLVED` | 0 | none - nothing names it | **DELETE** |
| `UNSUPPORTED_SYMBOL_OR_METADATA` | 0 | none - nothing names it | **DELETE** |
| `WORKER_STUCK_SEE_STUCK_THREADS_FILE` | 0 | none - nothing names it | **DELETE** |