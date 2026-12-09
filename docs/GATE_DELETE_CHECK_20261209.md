# Gate census check: the 95 DELETE rows against the code

Scope: read-only check of `docs/GATE_KEEP_DELETE_20261209.md` (commit d70fa48c) and `docs/gate_inventory_20261209.csv` (commit a77d883b).
Code read: `_archive/hl_stage2/HL_Live_Copy_Service_Core.py` at origin/integ/deploy-candidate-20261209 f8a3e117 (15,673 lines). Line numbers refer to that file.
No code was deleted or changed.

## Counts

- The census table has 127 rows: 32 KEEP and 95 DELETE. The brief said 99 delete rows; the file has 95. Please confirm which is right.
- Every DELETE row says "none - nothing names it", and most have "fires 0". That measures archive fires only. It does not show whether the code can emit the state. Many of the DELETE tokens are emitted on send, booking or error paths (table below), so the "nothing names it" reason is wrong for them.

## VERIFIED KEEP: DELETE rows that must stay (read in code)

| token | code (f8a3e117) | why it must stay |
|---|---|---|
| `UNRECORDED_SEND_BLOCK` | 12712–12718 | "no fill ends without a row" invariant. Writes the reject category for the same BLOCKED_NO_TERMINAL_RECORDED row that the census keeps as BOOKING. |
| `RELEASE_SEND_EXCEPTION` | 9296–9306 | Error booking. A raised startup send must be visible (balance stays owed, operator gets a row). |
| `SEND_ABANDONED_BY_RESTART` | 5674–5716 | Double-send protection on restart. Writes an unresolved send as UNKNOWN and states "Nothing was re-sent". |
| `OWNERSHIP_GATE_FILL_BOOKING_BREACH` | 10378–10384 | Ownership booking: a fill breach is written to the ledger (R9). |
| `LIQUIDITY_READ_FAILURE` | 12144–12150 | Fail-closed CRITICAL row when 24h notional is unreadable (commit bc597240, F1). Opens and adds stay blocked. |
| `MASTER_REAL_ORDERS_OFF` | 1056, 3403, 5360, 7760, 12206–12209 | Send switch OFF means nothing is sent. Used in the send-status mapping and the terminal-state write. |
| `SETTINGS_UNREADABLE` | 6498–6506 | Settings fault. Closes still send; entries are blocked and booked. |
| `REPLAY_DEFERRED_PROCESS_EXCEPTION` | 12526–12532 | Error booking on replay: one row per fill, not per retry (R21). |
| `INVALID_WIRE_SIZE` | 8228–8232 | Send-path reject terminal state (NO_SEND_INVALID_SIZE). |
| `PRICE_SANITY_REJECTED` | 9482–9486 | Price-sanity fail-closed terminal state (NO_SEND_PRICE_SANITY). |
| `SDK_UNAVAILABLE` and `SENDER_KEY_NOT_VALID` (with `*_ON_FOLLOWER_NETWORK`) | 1028–1054, 1114, 1130–1132 | Classifier mapping from raw status to the terminal state. Removing them sends these cases to an unmapped state. |
| `SEND_NOT_ATTEMPTED_RISK_BLOCKED` | 1054, 1132 | Risk-block mapping (R23). |
| `GATE_WOULD_BLOCK` | 12927–12928, 13386–13387 | Alert-only logging for the cycle gates (Boss rule, 16 Oct). The census says "nothing names it"; the code names it. |
| `LEDGER_EXCHANGE_NET_MISMATCH` | 11375–11378, 13917, 14366–14370 | Ledger-vs-exchange divergence (SET-009, commit db7b4b88). Also asserted in the snapshot test. |

## REVIEW: emitted on a send, close or booking path. Do not delete until read.

These were not read in full. Each token is emitted in code on a path that the census may be misreading.

- `EXCHANGE_RECON` (11370–11377), `KNOWN_EXTERNAL_POSITION_LEFT_ALONE` (11367–11370), `EXCHANGE_MANUAL_NET_MATCH` (11377–11378). Reconciliation. Relevant to the "never adopts or closes positions it did not open" invariant.
- `SERVICE_CREATED_UNLEDGERED` (2230, 2740, 11249–11336). Ledger write on service creation.
- `PRE_CUTOVER_NOT_SENT` (12684–12685) and `NO_SEND_BEFORE_LIVE_START` (12685). Send gate before live start.
- `RESTING_ENTRY_CANCEL_FAILED` (5831–6235). Error booking on cancel failure.
- `STANDING_CLOSE_CANCEL_FAILED_CLOSE_CONTINUES` (6647). Closes must never be blocked (R5).
- `ENTRY_RECOVERY_SAFETY_BLOCK` (6898–6899) and `ENTRY_ADD_RATE_LIMIT_RECOVERY_*` (6878, 6945, 6982). Safety block and recovery booking.
- `SEND_NOT_ATTEMPTED_CLOSE_AT_TARGET` (8321–8324, 12255–12259) and `NO_SEND_CLOSE_AT_TARGET` (8324, 12259). Close handling.
- `OWED_UNTIL_FLAT` and `HOLD_EXCESS` (7244). Hold logic.
- `WORKER_STUCK_SEE_STUCK_THREADS_FILE` (11889). Worker health.
- `SCOPE_SWEEP_FAILING` (13073–13074).
- `LIQUIDATION_NOT_APPLIED` and `LIQUIDATION_APPLIED` (10864–10897), with `MANUAL_REVIEW_LIQUIDATION` (10865).
- `PERP_INDEX_MAPPING_UNVERIFIED` (7922–7924, 9545). Mapping check.
- `SPOT_MARKET_SKIPPED` (19 hits, e.g. 1033–1040, 2369–2406). Classifier.
- `UNSUPPORTED_SYMBOL_OR_METADATA` (16 hits). Classifier.
- `UNKNOWN` and `UNKNOWN_LIFECYCLE` (39 and 8 hits). Fallback states. Confirm nothing maps to them.
- `UNRESOLVED` (19 hits). Fallback state.
- `ENTRY_BLOCKED_` (15 hits). Token ends in an underscore, so it may be a prefix match. Check for a `startswith` use before deciding.
- `OWNERSHIP_GATE_*` family. The census keeps the ownership gates and deletes `OWNERSHIP_GATE_FILL_BOOKING_BREACH`. The verified KEEP above covers that one.

## Notes

- Substring search finds many hits for short tokens (UNKNOWN, MANUAL_REVIEW, ENTRY_BLOCKED_). Those counts are rough.
- Verdicts are from reading the code paths above, not from running the tests. Tests were not run here.
- The census should be re-run with a code-emission check (is the token written by any path?), not an archive-fire check alone.
