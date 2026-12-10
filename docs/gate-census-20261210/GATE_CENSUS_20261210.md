# Gate census, HL_Live_Copy_Service_Core.py (20261210)

Branch: claude/gate-removal-20261210, off bd223ba9. File: _archive/hl_stage2/HL_Live_Copy_Service_Core.py (17,524 lines).
Method: grep for block/refuse/status sites, then read the entry path (cycle gates ~L15190-15242, send_if_allowed L9131-9276, _decision L5607-5661, _pre_send_ownership_gate L7503-7583, liquidity_block L3944, liq_parity_enabled L3730, stale_snapshot_replay_reason L1303) and helpers.
Rule sources: ops/BOSS_RULES_CHECKLIST.md (line numbers cited below), memory rulings (10 Dec 09:10Z known_external; testnet floor $1,000; fail-loud; any-age replay; parity).
Not yet verified: exhaustive coverage of the other ~12k lines. Sites not listed here were not found by grep for gate/block/refuse vocabulary. Line deltas are estimates until each commit reports its real delta.

## Headline
- 47 gate sites classified.
- REQUIRED: 21 (rule named).
- DELETE: 14.
- DISPUTED (needs a Boss ruling or a per-site decision): 12.
- Net-line estimate for the DELETE set: about -150 to -250 core lines. Unverified; Boss's rule is to divide estimates by 5 to 10 until a verifier quotes both sides.

## Cycle entry gates (L15190-15242; ENTRY/ADD only unless noted)
| ID | Gate | Line | Class | Rule / reason |
|---|---|---|---|---|
| C0 | SENDER_KEY_NOT_VALID | ~15193 | REQUIRED | credential failure, loud (checklist: sending gated by keys) |
| C1 | WS_FEED_STALE | ~15199 | DELETE | alert-only by default (HL_LIVE_GATES_ALERT_ONLY), no rule; WS staleness is an alert |
| C2 | COPY_POLL_STALE | ~15207 | REQUIRED | Boss rule 16 Oct: stale MASTER copy truth stays an ENTRY/ADD guard |
| C3 | UNRECONCILED_FILLED_SENDS | ~15211 | DELETE | compensates for an earlier fault; fault must be fixed at source and alerted, not gate every entry |
| C4 | TOO_MANY_ACTIVE_WALLETS | ~15222 | REQUIRED | checklist line 11: wallet cap 10 |
| C5 | DAILY_LOSS_LIMIT_REACHED (_daily_loss_block) | ~15225 | REQUIRED | Boss control "loss limit"; OD-07 still open, so confirm the threshold is Boss-set |
| C6 | SCOPE_SWEEP (_scope_sweep_block) | ~15228 | DISPUTED | fail-closed on sweep coverage; compensates for read coverage |
| C7 | BUILDER_DEX_LIST_UNAVAILABLE | ~15231 | REQUIRED | Boss 12-07 ruling: builder list fails closed |
| C-ALERT | HL_LIVE_GATES_ALERT_ONLY wrapper (clears C1/C3-type blocks to alert) | ~15236 | DELETE | the wrapper exists only to soften gates; removing C1 and C3 removes its purpose |

## Send path, send_if_allowed (L9131-9276)
| ID | Gate | Line | Class | Rule / reason |
|---|---|---|---|---|
| S1 | INTENT_NOT_SEND_ALLOWED | ~9132 | REQUIRED | switch states |
| S2 | stale_snapshot_replay_reason (drops WS-snapshot copies) | ~9134 / L1303 | DELETE | conflicts with any-age replay ruling; 12-07 audit found STALE_SNAPSHOT_REPLAY_SKIPPED drops fills; durable poll already processes the fill |
| S3 | settings_fault retry, ENTRY_BLOCKED_SETTINGS_UNREADABLE | ~9139-9147 | REQUIRED | fail-loud read; closes never blocked (checklist line 5) |
| S4 | master switch OFF (MASTER_REAL_ORDERS_OFF) | ~9151-9157 | REQUIRED | send switch OFF sends nothing |
| S5 | sender_key_invalid | ~9159 | REQUIRED | credential |
| S6 | CLOSE-only blocks ENTRY/ADD | ~9161-9162 | REQUIRED | send switch CLOSE ONLY |
| S7 | entry_block_reason passthrough | ~9163-9164 | REQUIRED | carries C-gate result; falls away if C-gates are removed |
| S8 | leader_reduced_since (SEND_BLOCKED_LEADER_ALREADY_REDUCED) | ~9165-9166 | DISPUTED | "opens what the leader opens": may be a stale-entry guard; Boss to confirm |
| S9 | _pending_close_for_add hold (_hold_add_for_pending_close) | ~9167-9170 / L8889, L8941 | DISPUTED | Boss ruling 12-05 "PENDING-CLOSE BALANCE" exists; text not re-read here |
| S10 | _close_fault_block (ADD_BLOCKED_CLOSE_FAULT) | ~9171-9177 / L9103 | DELETE | blocks adds to compensate for a stuck close; not in any rule; the close fault must alert, not gate entries |
| S11 | _one_sided_book_block (ENTRY_BLOCKED_ONE_SIDED_BOOK) | ~9178-9183 / L9043 | DELETE | market-quality gate not in any Boss rule; liquidity rule is the only one (checklist line 12) |
| S12 | ownership-gate lag wait loop (truth_refresh x3, sleeps up to HL_LIVE_UNEXPLAINED_WAIT_SEC=6s) | ~9188-9205 | DELETE | compensates for lag; a state lag must not become a trade-time wait (Boss 30 Oct: no patching around state) |
| S13 | second master-switch and CLOSE-only re-checks after the ownership wait | ~9209-9216 | DELETE | redundant once S12 is removed; the first checks already ran |
| S14 | liq_parity_block (LIQ_PARITY_BLOCKED) | ~9217-9222 / L6292 | REQUIRED | checklist line 17: mainnet parity or better |
| S15 | PENDING_EXIT_GUARD_ACTIVE (duplicate close, same intent in flight) | ~9225-9238 / L8831 | DISPUTED | idempotency on the close path; it blocks a second copy of the same close, not a leader close. Needs a ruling on whether it counts as "closes never blocked" |

## Ownership gate, _pre_send_ownership_gate (L7503-7583)
| ID | Gate | Line | Class | Rule / reason |
|---|---|---|---|---|
| O1 | OWNERSHIP_GATE_MISSING_AUDIT_PROOF | ~7508 | DISPUTED | loud fail-closed on missing audit proof; applies to all lifecycles, including closes |
| O2 | OWNERSHIP_GATE_MISSING_EXCHANGE_PROOF (applies to closes) | ~7511 | DELETE (for closes) | checklist line 9: unreadable net, re-read once and send owned size; closes never blocked. Keep the loud alert |
| O3 | XYZ_READ_UNVERIFIED_ENTRY_BLOCKED | ~7515 | DISPUTED | entry-only fail-closed; should go once the XYZ read is DEX-aware (soak note) |
| O4 | OWNERSHIP_GATE_UNEXPLAINED_EXCHANGE_POSITION (ENTRY/ADD) | ~7535-7545 | DISPUTED, BOSS DECISION | 10 Dec: outside holdings irrelevant. But this is the netting guard (ENG-016): an entry would net into inventory the engine does not own. Removing it is a real choice |
| O5 | OWNERSHIP_GATE_UNEXPLAINED_EXCHANGE_POSITION (closes) | ~7557-7566 | REQUIRED | checklist line 9 and the invariant "never close what the engine did not open" |
| O6 | OWNERSHIP_GATE_SIGN_CONFLICT (closes) | ~7549-7555 | DELETE | blocks a close; closes are never blocked (line 5). Alert instead |
| O7 | OWNERSHIP_GATE_NO_MATCHING_WALLET_SLEEVE (closes) | ~7575-7582 | REQUIRED | checklist line 9: no ownership record, send nothing, alert |
| O8 | known_external_coins exemption (gate L7532-7535; report L3151-3185; reconciliation L12836-12847) | several | DELETE | Boss 10 Dec: engine knows only its own sleeves; the list and labelling are unneeded |

## Sizing and decision, _decision (L5607-5661) and helpers
| ID | Gate | Line | Class | Rule / reason |
|---|---|---|---|---|
| D1 | wallet disabled / mode OFF | ~5609-5612 | REQUIRED | switch states |
| D2 | CLO blocks entries/adds | ~5614 | REQUIRED | switch states |
| D3 | symbol blocklist / allowlist (entries only) | ~5616-5619 / L3962 | REQUIRED | Boss controls; blocklist empty |
| D4 | liquidity floor (liquidity_block, opens and adds only, fail-closed on unknown volume) | ~5620-5622 / L3944 | REQUIRED | Boss ruling: testnet floor $1,000; checklist line 12 |
| D5 | flat wallet receives leader close, SEND_NOT_ATTEMPTED_NO_MANUAL_POSITION | ~5628-5630 | DELETE | duplicates O7 (no matching sleeve) |
| D6 | copy_notional <= 0 (MANUAL_REVIEW) | ~5632-5633 | REQUIRED | sizing sanity; nothing to send |
| D7 | BELOW_MIN_NOTIONAL | ~5634-5635 | REQUIRED | exchange minimum |
| D8 | no fresh follower price (SEND_BLOCKED_RISK) | ~5636-5637 | DELETE | Boss ruling (b): follower price missing uses the leader fill price fallback |
| D9 | max order notional | ~5639-5640 | DISPUTED | a Boss-set control or dead config; default unset |
| D10 | max wallet exposure + resting unreadable | ~5642-5649 | DISPUTED | same as D9 |
| D11 | unowned inventory (ENG-016) | ~5652-5654 / L5237 | DISPUTED | tied to O4 (netting guard) |
| D12 | total and per-asset exposure caps, follower exposure unavailable | ~5656-5658 / L5345 | DISPUTED | "caps: Boss only" (checklist); keep if Boss sets them |
| X1 | blocked_locally (L5397) | L5397-5420 | DELETE | duplicate of _decision and send_if_allowed logic, used only to skip prewarm; a wrong answer is hidden |
| X4 | liquidity read fail-closed | L3944 | REQUIRED | part of D4 |
| X5 | liq_parity_enabled env and global off switch (L3730) | L3730-3738 | DISPUTED | mainnet must keep strict parity; the testnet off switch is the only part that could go |

## Counts
- REQUIRED 21: C0, C2, C4, C5, C7, S1, S3, S4, S5, S6, S7, S14, O5, O7, D1, D2, D3, D4, D6, D7, X4.
- DELETE 14: C1, C3, C-ALERT, S2, S10, S11, S12, S13, O2 (closes), O6, O8, D5, D8, X1.
- DISPUTED 12: C6, S8, S9, S15, O1, O3, O4, D9, D10, D11, D12, X5.

## Decisions needed from Boss before removal
1. O4 and D11 (netting guard for entries into coins the engine does not own). Removing it means entries can net into an outside position. Recommendation: keep until Boss rules.
2. S15 (duplicate-close guard) and S9 (pending-close hold on adds): do these count as "closes never blocked"?
3. C5 (daily loss limit, OD-07): confirm the threshold is Boss-set.

## Removal order (proposed, red-first, one commit per group)
G1: known_external exemption and report labelling (O8).
G2: lag wait loop and second master-switch re-checks (S12, S13).
G3: close-fault and one-sided-book entry gates (S10, S11), plus the alert-only wrapper and WS and unreconciled-fill gates (C1, C3, C-ALERT).
G4: blocked_locally (X1) and the duplicate flat-wallet guard (D5).
G5: stale snapshot drop (S2), after the any-age replay test is green.
G6: sign-conflict and missing-exchange-proof blocks on closes (O6, O2-for-closes), with alerts kept.
G7: no-fresh-price block replaced with the leader-price fallback (D8).

---

# Census v2: overnight-lane and reviewer-added checks (10 Dec 2026, branch claude/gate-removal-20261210)

Scope: refuse / block / hold / review / unresolved status families in HL_Live_Copy_Service_Core.py and HL_Copy_App_SSOT.py
(about 75 distinct status strings grouped into about 45 families). For each family: when it first entered the code (git log -S,
oldest commit that introduced the string) and which Boss rule requires it. "No rule" means no line in ops/BOSS_RULES_CHECKLIST.md
or Boss ruling in project memory names it. Rule basis is my reading of the checklist text, not a verified legal reading, so
each KEEP below should be checked by the reviewer.

## Headline
- Families: about 45.
- KEEP, backed by a named Boss rule: about 14 families.
- DELETE, no Boss rule behind it: about 22 families.
- NEEDS RULING or INDIRECT (a status name that only consumes another gate's output, to be removed with its producer): about 9 families.
- Two families were removed earlier in this branch (wallet alias, too-many-wallets). Their remaining status names are listed under DELETE.

## KEEP (rule named)
| Family (status strings) | First in code | Rule |
|---|---|---|
| SENDER_KEY_NOT_VALID, CREDENTIALS_MISSING | 2026-10 | credential failure is loud; checklist line 5/send-switch semantics |
| SEND_BLOCKED_SENDER_KEY_NOT_VALID | 2026-10 | same as above |
| BLOCKED_OFF, MASTER_REAL_ORDERS_OFF, ENTRY_BLOCKED_GLOBAL_CLOSE_ONLY | 2026-10 | send switch: OFF sends nothing, CLOSE ONLY reductions only (task brief; checklist line 34-ish) |
| LIQ_PARITY_BLOCKED, LIQ_PARITY_BLOCK, VALID_BLOCKED_BY_LIQ_PARITY | 2026-10 | checklist line 17: mainnet parity or better |
| SYMBOL_UNRESOLVED, SYMBOL_BLOCKED, SYMBOL_NOT_ALLOWED, SEND_NOT_ATTEMPTED_SYMBOL_UNRESOLVED | 2026-10 | exchange cannot trade the coin; liquidity rule checklist line 12 for the list side |
| BELOW_MIN_NOTIONAL, VALID_BLOCKED_BY_MIN_NOTIONAL | 2026-10 | exchange minimum order |
| TOO_MANY_ACTIVE_WALLETS | removed in 7217491 | checklist line 11 says run on polling; deleted |
| COPY_POLL_STALE | 2026-10 | Boss rule 16 Oct: stale MASTER copy truth stays an ENTRY/ADD guard |
| DAILY_LOSS_LIMIT_REACHED | 2026-10 | Boss control "loss limit" (checklist line 100 "loss limit: Boss only"); OD-07 still open, threshold to be confirmed |
| BUILDER_DEX_LIST_UNAVAILABLE | 2026-12-07 | Boss 12-07 ruling: builder list fails closed |
| PERP_INDEX_MAPPING_UNVERIFIED, SYMBOL_CACHE_MISS | 2026-10 | a symbol that cannot be mapped cannot be sent; not a gate on closes |
| ENTRY_BLOCKED_SETTINGS_UNREADABLE, SETTINGS_UNREADABLE | 2026-12-08 | fail loudly on an unreadable settings file (Boss 30 Oct "fault is a loud error"); closes never blocked |
| OWNERSHIP_GATE_NO_MATCHING_WALLET_SLEEVE (closes) | 2026-10 | checklist line 9: no ownership record, send nothing and alert |
| OWNERSHIP_GATE_UNEXPLAINED_EXCHANGE_POSITION (closes) | 2026-10 | checklist line 9 and "never close what the engine did not open" |

## DELETE (no Boss rule behind it)
| Family | First in code | Why |
|---|---|---|
| WALLET_ADMISSION_HELD | 2026-12-10 0803a89 (overnight lane) | alias admission, removed the refusal this session; the hold path now only fires on disabled wallets, so delete with its producer |
| UNRECOGNISED_HOLD | 2026-12-10 14fd2ce | a hold-reason matcher added to the same overnight batch; no rule |
| STANDING_CLOSE_HELD_BELOW_MIN | 2026-12-10 0e29800 | holds a sub-minimum close remainder; checklist line 5 says closes are never blocked, so it is a block on closes |
| OWED_HELD_MISMATCH | 2026-12-07 5f7f986 | owed-queue held-record mismatch; compensates for owed-close state |
| UNRESOLVED_START_POSITION | 2026-11-26 95132ea | fail-closed when a reduction fraction cannot be established; the reduction must be sized from the sleeve, so no unresolved state should exist; remove with the sleeve fraction fallback |
| SEND_OUTCOME_REVIEW_REQUIRED, REVIEW_REQUIRED, SYMBOL_REVIEW_REQUIRED, CONFIG_REVIEW_REQUIRED, EXCHANGE_CALL_ERROR_REVIEW_REQUIRED | 2026-10-15 6028bcc | review-state statuses; no rule asks for a review state on the send path (the alert path covers it) |
| RESTING_ENTRY_FILL_UNVERIFIED, REPLAY_DEFERRED_TRUTH_UNREADABLE | 2026-10-15 6028bcc | deferral on unreadable truth: the "no designed fallback for unreadable state" ruling (checklist line 113) |
| HOLD_PENDING_CLOSE, ADD_HELD_PENDING_CLOSE, VALID_PENDING_CLOSE_HELD, HELD_ENTRY_ALREADY_SENT | 2026-10 to 2026-12 | adds held behind a pending close; the Boss 12-05 PENDING-CLOSE BALANCE ruling is about the balance, not a hold, so delete the hold |
| ADD_BLOCKED_CLOSE_FAULT, CLOSE_FAULT rows | 2026-10 | adds blocked by a resting close (G3 target, still in place) |
| HOLD_DUST_OR_AGGREGATE | 2026-10 | dust hold; no rule |
| HELD_FLIP_OPEN, HELD_FLIP_OPEN_WAITING, HELD_FLIP_OPEN_NOT_DURABLE | 2026-12 | flip-open holds; flip rule (checklist 9, close flip on net) does not require a hold on the open |
| ENTRY_SAFETY_BLOCK, RISK_OR_BUDGET_BLOCK, SEND_BLOCKED_RISK | 2026-10 | the risk/budget gates in _decision (D9-D12) |
| SEND_BLOCKED_LEADER_ALREADY_REDUCED | 2026-10 | stale-entry guard (S8), not in a rule |
| WS_FEED_STALE, HL_LIVE_BLOCK_ENTRIES_ON_UNRECONCILED_FILLS, UNRECONCILED_FILLED_SENDS | 2026-10 | C1 and C3 from census v1 (alert-only and compensating) |
| ENGINE_CLOSE_RETRY_REQUIRED, EXIT_RECOVERY_REQUIRED, MANUAL_EXIT_RECOVERY_REQUIRED | 2026-10 | close-recovery rows; 12-07 audit says these have no consumer. Keep closes, delete the no-consumer rows |
| DUPLICATE_BLOCKED, BLOCKED_DUPLICATE_PRE_SEND, BLOCKED_DUPLICATE_DEDUPE_STORE | 2026-10 | dedupe blocks on sends; idempotency is needed but a dedupe *block* should be a store check, to be reviewed (see NEEDS RULING) |
| STALE_WS_SNAPSHOT_IGNORED, STALE_SNAPSHOT_REPLAY_SKIPPED | 2026-10 | S2/G5 target; conflicts with any-age replay ruling (12-07) |
| XYZ_READ_UNVERIFIED_ENTRY_BLOCKED | 2026-12 | O3 target; delete once XYZ read is DEX-aware |
| BLOCKED_NO_TERMINAL_RECORDED, BLOCKED_SEND_UNCLASSIFIED, UNCLASSIFIED_SEND_BLOCK, UNRECORDED_SEND_BLOCK | 2026-10 | classification bookkeeping for blocks; with the blocks gone these have no producer |
| SEND_NOT_ATTEMPTED_RISK_BLOCKED, VALID_BLOCKED_BY_SAFETY_GATE, VALID_BLOCKED_BY_OWNERSHIP_GATE, VALID_BLOCKED_BY_SYMBOL_GATE, VALID_BLOCKED_BY_DUPLICATE_OR_REPLAY, VALID_BLOCKED_ALREADY_RESTING_FILLED | 2026-10 | reconciliation classifiers for blocks above; delete with their producers |
| OWNERSHIP_CONTRACT_BLOCK, OWNERSHIP_GATE_BLOCKED, OWNERSHIP_GATE_MISSING_AUDIT_PROOF, OWNERSHIP_GATE_MISSING_EXCHANGE_PROOF, OWNERSHIP_GATE_SIGN_CONFLICT (closes) | 2026-10 | O1, O2, O6 (census v1): sign conflict removed in G6, missing-proof on closes is G-O2 |
| SEND_NOT_ATTEMPTED_NO_MANUAL_POSITION | 2026-10 | D5, duplicate of the no-sleeve gate |
| SYMBOL_UNAVAILABLE (liquidity) | 2026-10 | D4 is KEEP; only the label family is delete if the reason is moved to the one liquidity check |

## NEEDS RULING or INDIRECT
- ENTRY_BLOCKED_ONE_SIDED_BOOK: already removed (G3a, e2e64ee).
- ENTRY_BLOCKED_ knob (the prefix family): removed with its producers.
- BLOCKED_PROCESS_EXCEPTION, BLOCKED_SEND_EXCEPTION, SEND_EXCEPTION: a process exception is a loud failure; KEEP as an alert, not a block; ruling needed on whether it stops the send.
- ENTRY_RECOVERY_SAFETY_BLOCK, ENTRY_ADD_RATE_LIMIT_RECOVERY_BLOCKED_SAFETY: rate-limit recovery; no rule found; likely delete; ruling needed.
- CREDENTIALS_MISSING: already in KEEP above.
- HL_LIVE_BLOCK_ENTRIES_ON_UNRECONCILED_FILLS: see DELETE (C3).

## Method note and limits
- The git first-introduced commit comes from `git log -S` on the status string; several strings were introduced in one big commit (6028bcc, 2026-10-15) so the date reflects the file, not the rule's origin.
- Each DELETE needs its own red test (group removal), and the KEEP rule citations should be read by the reviewer. I did not check every one of the 333 core commits since 25 Nov.
- Census v2 is family-level, so the net-line estimate for these deletions is not computed here; the commit-level numstat will report it.
