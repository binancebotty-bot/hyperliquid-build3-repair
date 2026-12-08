# Sleeve divergence investigation — 2026-12-08

Scope: offline source/history and audit-CSV analysis only. Production source is pinned to `ad532a1fa36990deac6a70be7687d5ea76af2e36` in `C:/Users/wigmore/hyperliquid-testnet-83863ed1`; no live process, exchange endpoint, order path, key, or `.env` was touched/read. Row numbers below are 1-based physical CSV lines (header is line 1).

## A. Fill classification and sizing

Compared the two keep tags, `keep/engine-two-month-20260602` (`cb5f1d3de3cc966c645ceee7ace1c4c53fb1ac17`) and `keep/build-june-20260602` (`738c49811a09c2ad09a7350d45408db2a2fcb170`), with the exact `ad532a1f` source. Both keep tags contain the same relevant `IntentBuilder` logic. The user-named standalone `history/evidence/HL_Live_Copy_Service_Core.py.bak_pre_convergence_wiring_20260602` file is not present in the ad532 checkout; the matching 7,705-line preserved source is represented by the first keep tag's `_archive/hl_stage2/HL_Live_Copy_Service_Core.py` (same baseline SHA recorded in the certification docs). Tag-qualified file/line references below make the source side reproducible.

Both old and live code first classify relative to that leader wallet's own `(wallet, coin)` sleeve: flat sleeve → ENTRY; fill side opposite the sleeve → EXIT/reduce; same side → ADD (`keep/engine-two-month-20260602:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:2111-2119, 2355-2359`; `keep/build-june-20260602:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:2111-2119, 2355-2359`; `ad532a1f:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:3940-3948, 4574-4577`). This classification does not use the aggregate account coin net to decide which leader sleeve is reducing.

The divergences are:

1. **Live splits a leader-side reversal into close then new entry; keep builds do not.** `build_all` checks the leader's `startPosition` against fill side/size. If the fill crosses the leader through flat, it creates a close-sized fill and an opening remainder, builds the close first, then builds the entry with the sleeve temporarily flat (`ad532a1f:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:4538-4563`; caller at `:11793`). Both keep tags expose only `IntentBuilder.build` in this path; they classify the event from the follower sleeve and have no corresponding `build_all` split (`keep/engine-two-month-20260602:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:2343-2364` and `keep/build-june-20260602:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:2343-2364`).
2. **Partial sleeve reduction size differs.** Keep tags size every `lifecycle == EXIT` to the entire wallet sleeve, irrespective of how much the leader reduced (`keep/engine-two-month-20260602:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:2348-2363` and `keep/build-june-20260602:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:2348-2363`). Live sizes a proven partial leader reduction by `min(1, abs(fill.size)/abs(leader_start)) * abs(follower_sleeve_before)`, capped to the sleeve; if the leader is proven flat, it closes the full sleeve (`ad532a1f:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:4577-4625`).
3. **A supplied leader position can invalidate an EXIT; absent metadata falls back to a full-sleeve close.** If `startPosition` is missing, live uses the full follower sleeve (capped at `abs(before)`) and marks the sizing unproven; malformed metadata likewise falls back unless a valid flat proof is present. With a valid `startPosition`, a fill that does not prove a non-reversing leader reduction, or whose size exceeds the leader's starting position, becomes an `UNRESOLVED` zero-size intent (`ad532a1f:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:4583-4619`). Both keep tags simply size the EXIT to the full sleeve without that leader-start validation (`keep/engine-two-month-20260602:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:2358-2363`; `keep/build-june-20260602:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:2358-2363`).
4. **Proportional entry/add sizing changed; fixed sizing did not.** Both keep tags use configured `leader_equity_base` with a 10,000 fallback for proportional sizing (`keep/engine-two-month-20260602:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:2412-2420`; `keep/build-june-20260602:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:2412-2420`). Live instead obtains current leader equity and returns zero/sets a sizing block when equity is unavailable (`ad532a1f:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:4700-4713`). Fixed mode still uses the configured fixed notional in each build. EXIT sizing overrides entry/add notional with the wallet sleeve logic above.

`_is_leader_close_fill` is not a divergence: both versions use the same positive `dir`/`reduceOnly` metadata check for the separate guard against opening a reverse position from a flat follower sleeve (`keep/engine-two-month-20260602:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:2397-2410` and `keep/build-june-20260602:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:2397-2410`; live at `ad532a1f:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:4685-4698`).

**Forensic implication:** the 2026-12-05 rows are already `EXIT`s in the audit (not new shorts). In the 2026-12-07 episode, `_pending_exit_blocked` keys the pending close by `(sleeve_id, intent_id)` and returns unblocked when the stored intent ID differs (`ad532a1f:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:6934-6951`); it is not a one-close-per-sleeve reservation. `_close_wire_plan` caps a normal close against the current wallet sleeve (`ad532a1f:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:6665-6682`), and the ledger's sleeve is updated by recorded copy fills (`ad532a1f:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:6654-6661` plus `:3950-3979`), not by subtracting an outstanding close at send time. Therefore distinct close intents can each be sized to the same stale sleeve before the copy-fill poll/reconciliation changes that ledger view. The ledger-lag branch instead consults durable fill-proven quantity (`ad532a1f:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:6646-6663, 6678-6707`); these findings do not establish that the four sends took that branch.

## B. Convergence live-sending commit and kill flag

`git log -S start_convergence_thread` identifies `4fceef044459a8957441ac976a49c3e1995e9a37`, parent `cff92fa18622de23b7849edade17be9e7fd20e79`, authored and committed 2026-10-10 08:16:13Z by Claude (`noreply@anthropic.com`). Subject: “Engine: never lose a leader exit, close dust, send busy leaders' fixed copies as fewer orders”. The body says the convergence thread runs “while armed,” verifies the leader flat/opposite-side on two reads and closes via normal leader-close path; also describes sub-$10 reduce-only closes and merging fixed fills. This commit is the `start_convergence_thread` introduction; live wiring is at `ad532...:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:12519-12540`.

The associated PR is #20, “Engine: never lose a leader exit, close dust, fewer orders for busy leaders” (merged 2026-10-10 08:23:09Z): https://github.com/binancebotty-bot/hyperliquid-build3-repair/pull/20. The commit body and retrieved PR description/comments/reviews contain no Boss ruling or Boss authorization citation for live convergence sending. The commit's own prose says the convergence thread runs “while armed”; it does not cite an approval. The relevant authored code connects `start_convergence_thread` in `ad532...:12519-12540, 14878`.

`convergence_order_authority_kill` does not appear in tracked ad532 Python/JSON/Markdown/YAML files, and the exact `hl_live_copy_audit_testnet/live_config.json` at `C:/Users/wigmore/hyperliquid-testnet-83863ed1/_archive/hl_stage2/hl_live_copy_audit_testnet/live_config.json` has no such key. Its value was **absent/unset**, not `true` or `false`; this says nothing about unrelated configuration or hidden process environment.

## C. The 0x8067 BTC short of -0.00462: both origins?

**Finding: the 2026-12-07 oversell is the direct, row-proven origin of the recorded -0.00462 sleeve. The 2026-12-05 sell-as-new-short story is not supported by the contemporaneous intent/fill rows; it describes close sells that reduced a long sleeve.** Both windows contain sells, but the evidence does not make both stories causal origins of this short.

### 2026-12-05 window — sells were classified as closes

In `append_only/order_intents.csv`, lines 944-947 are 0x8067 BTC SELL leader-fill intents created 03:24:21–03:27:36 (the first corresponding copy fill below is logged at 03:25:02). All carry `notes=lifecycle=EXIT`, `reduce_only_intended=True`, positive `wallet_position_before` values (+0.00414, +0.00364, +0.00334, +0.00334), and the wallet-specific `...::BTC` sleeve; the later rows include merged leader fills. Line 943 is an earlier 03:22:18 EXIT outside that interval. In `live_fills.csv` lines 87-89, exchange-order-id-matched SELL fills at 03:25:02, 03:26:15, and 03:27:38 move this sleeve +0.00414 → +0.00364 → +0.00334 → +0.00254. The matched OIDs are 66537155535, 66537261081, and 66537337653. These contemporaneous intent/fill rows are closes that reduce a long sleeve, not sells booked as a new short.

### 2026-12-07 window — four fills caused the short

`append_only/send_attempts.csv` lines 468-475 show four separate SELL close attempts, each `copy_size=0.00154`, and four distinct intent IDs / exchange order IDs:

- line 469: intent `cdbc117e548436e3c1d369b8e9c9521d`, OID 66726096464, filled 20:00:26.492;
- line 471: intent `768102b097b2840aec9287521fdd5769`, OID 66726096945, filled 20:00:27.819;
- line 473: intent `751831d8a161870824da33d27e626578`, OID 66726099100, filled 20:00:29.870;
- line 475: intent `6729fc9c86ddca3fef0c3eaef072c808`, OID 66726100015, filled 20:00:31.552.

The `live_fills.csv` transitions at lines 150-154 corroborate the result: +0.00154 → 0.0 → -0.00115 → -0.00154 → -0.00308 → -0.00462, keyed to the four OIDs above. The second order is represented by two fill rows (0.00115 and 0.00039, total 0.00154); the other three orders each contribute 0.00154. Four orders therefore sold 0.00616 BTC against 0.00154 BTC owned, leaving -0.00462 BTC.

`reconciliation.csv` lines 88476, 88478, 88480, 88488 mark the four respective intents `CLOSE_RETRY_SENT`; lines 88483-88489 record their fills. Earlier lines 88431-88468 contain `PENDING_EXIT_GUARD_ACTIVE` records referring to a different prior intent (`d46f4dd784296f4d3c760d1a2a09dc2c`). The source guard compares the `(sleeve_id, intent_id)` key and explicitly returns unblocked on a different stored intent (`ad532a1f:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:6934-6951`); therefore it does not enforce one close per sleeve. `_close_wire_plan` normally caps against the current sleeve (`ad532a1f:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:6665-6682`); with `ledger_may_lag=True` it caps through fill-proven ownership instead (`ad532a1f:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:6646-6663, 6678-6707`). The audit proves four same-size sends and the resulting short; the source shows why same-intent dedupe alone could not prevent distinct close intents. It does not establish which close-plan branch each order took.

## Evidence boundary

The live checkout was only read through Git objects and local audit CSV/config fields. No live service was contacted, no engine state was changed, and no orders were placed. This report is source/audit analysis, not a claim that the engine was tested or that external exchange state was queried.

## D. Task B: 2026-10-08 build vs 2026-12-08 integration

This section is the requested two-build comparison, separate from the preceding keep-tag/ad532 forensic analysis.

- **Older build:** `81c394bd30329606c5dfd5d8be81c2eaa2106890` (2026-10-08).
- **Newer build:** `717de075cf5e6d2b4f5e95f0e60a23bf33501feb`, resolved from `refs/heads/integ/fixbatch-20261208`; the `717de075` required prefix matches.
- **Delivery base:** `ad532a1fa36990deac6a70be7687d5ea76af2e36`.

### Open/reduce classification

**Older: account-net convergence.** A genuine leader event updates that wallet's event lineage; proportional mode maps leader position by configured scale, while fixed mode uses persisted attributed fixed-sleeve units (`81c394bd:_archive/hl_stage2/HL_Live_Copy_Service.py:2288-2313, 2316-2327, 2359-2376, 832-850`). `convergence_order_for_coin` aggregates the wallet event positions into one `desired_net` and compares it against account `actual_net` (`HL_Live_Copy_Service.py:2599-2623`). The shadow planner holds on unknown leader or in-flight; it classifies opposite-sign target/actual as a reduce-only flatten leg followed by a pending open, otherwise `abs(desired) < abs(actual)` is reduce/flatten and the residual direction is open/add (`81c394bd:_archive/hl_stage2/convergence_shadow.py:58-118`).

**Newer: intent lifecycle plus per-leader close policy.** Core trusts valid explicit `lifecycle=` notes/reason first, then infers `ENTRY`, `ADD`, `EXIT`, or `REDUCE` from the prior wallet position and signed delta; otherwise lifecycle is unknown (`717de075:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:936-961`). `_reduce_only_for_intent` marks `REDUCE`/`EXIT` reduce-only by default and `ENTRY`/`ADD` not reduce-only (`Core.py:6665-6673`). The operative `_close_wire_plan`, though, normally sends an owned close **without** reduce-only: a leader's close may need to change the shared account net through/away from flat to follow that sleeve. Reduce-only is reserved for specified special cases such as dust/sub-minimum or size precision unavailable (`Core.py:6734-6761, 6784-6801`).

**Difference:** the old planner decides from aggregate target-vs-account-net movement and performs a two-leg flatten/open for a sign reversal. New Core first labels the individual intent and can send a non-reduce-only close sized to that leader's ownership, even where the resulting account movement is not a pure reduction. The lifecycle label alone does not describe the final wire reduce-only flag.

### Sleeve sizing

- **Older:** proportional sleeve is leader position × proportional scale; fixed sleeve is the persisted slice sum. These values form the aggregated desired account net; planner order size is the delta from actual net, not simply the requesting leader's close amount (`81c394bd:_archive/hl_stage2/HL_Live_Copy_Service.py:832-850, 2316-2327, 2599-2623`; `convergence_shadow.py:99-118`).
- **Newer:** close size is bounded by current wallet+coin ledger sleeve (or fill-proven ownership when ledger may lag), then capped by ownership minus same-side standing close. The normal path floors the owned close delta, may include eligible held-close amount, then applies the sleeve cap again (`717de075:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:6749-6758, 6774-6801, 6803-6810`). Excess over readable net may be held as owed rather than sent by that path (`Core.py:6834-6851`).
- **Result:** old order size is a net-convergence delta; new close size is per-leader owned sleeve quantity with fill-proof/standing-close caps. Offsetting sleeves can make those materially different.

### In-flight reservation scope

The old per-coin in-flight hold lived in the **dry-run service / shadow-planner path**: `HL_Live_Copy_Service.py` stores the reservation through `mark_in_flight`/`settle_in_flight` (`81c394bd:_archive/hl_stage2/HL_Live_Copy_Service.py:2509-2555`), reloads unresolved sends from existing service state (`:2122-2129`), and passes the hold into the planner's `IN_FLIGHT_HOLD` gate (`81c394bd:_archive/hl_stage2/convergence_shadow.py:58-84`). This documents planner reservation semantics; it is **not proof of live concurrency safety** in that older build. Newer Core has a distinct per-coin thread lock around `_process_leader_fill`, serializing same-coin sends while different coins proceed in parallel (`717de075:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:11322-11345`).

### Graph evidence

The old graph stamp is `81c394bd30329606c5dfd5d8be81c2eaa2106890` (615 nodes, 1,963 links). A fresh Graphify build at the exact newer revision stamps `built_at_commit=717de075cf5e6d2b4f5e95f0e60a23bf33501feb` and `Built from commit: 717de075` (4,935 nodes, 13,448 links); `HL_Live_Copy_Service_Core.py` and `convergence_shadow.py` are represented in its source-file coverage. The build used `update . --force --no-cluster`, then `cluster-only . --no-label --no-viz`, in a clean detached worktree at the target commit.
