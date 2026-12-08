# Sleeve divergence investigation — 2026-12-08

Scope: offline source/history and audit-CSV analysis only. Production source is pinned to `ad532a1fa36990deac6a70be7687d5ea76af2e36` in `C:/Users/wigmore/hyperliquid-testnet-83863ed1`; no live process, exchange endpoint, order path, key, or `.env` was touched/read. Row numbers below are 1-based physical CSV lines (header is line 1).

## A. Fill classification and sizing

Compared `keep/engine-two-month-20260602` (`cb5f1d3de3cc966c645ceee7ace1c4c53fb1ac17`) and `keep/build-june-20260602` (`738c49811a09c2ad09a7350d45408db2a2fcb170`) with `ad532a1f`'s `_archive/hl_stage2/HL_Live_Copy_Service_Core.py`. The two keep-tagged versions have identical `IntentBuilder` behavior in the relevant logic. The older baseline stores only the follower's own per-wallet/coin sleeve in `ManualLedger` and classifies each fill against that sleeve (`keep/...:2111-2136, 2355-2363`). An opposite-side fill against the sleeve is EXIT; same-side fill is ADD; a flat sleeve is ENTRY. It does not use the account's aggregate coin net to decide whether this leader is reducing.

The live candidate still first classifies by the individual wallet sleeve (`ad532...:3940-3965, 4577-4579`), but then adds a leader-position-evidence classifier/override (`:4525-4563`) and quantity calculation (`:4590-4625`). The resulting differences are:

1. **Leader-fill evidence is now a gate for close/reduce:** live uses raw fill direction and leader `startPosition`/`endPosition` to decide whether an opposite-side fill actually reduced the leader, and can return `UNRESOLVED` when reduction is not proven (`:4525-4563, 4590-4619`). The two keep builds use sleeve-side lifecycle classification and their `_is_leader_close_fill` recognizes positive close-direction metadata only (`keep/...:2397-2418`); it does not run the live start-position verification/cap logic. Thus “opposite side to copied sleeve” alone can no longer produce a live reduce if the leader-side evidence is absent, malformed, exceeds the starting position, or indicates a flip.
2. **Partial leader reduce is ratio-sized, not whole-sleeve:** in live, a proven non-flat leader reduction computes `fraction = min(1, abs(fill.size)/abs(leader_start))`, then closes only that fraction of this wallet's current sleeve, capped by `abs(before)` (`ad532...:4604-4625`). The keep versions make any `lifecycle == EXIT` copy the entire wallet sleeve (`keep/...:2358-2363`), regardless of leader fill being partial. A fill that leaves the leader non-flat therefore differs materially: proportional reduction in live vs full sleeve exit in the keep baseline.
3. **Leader-flat closes remain full-sleeve:** live explicitly uses `abs(before)` when the leader is proven flat (`:4590-4603`); keep uses `abs(before)` for every EXIT (`keep/...:2359-2363`).
4. **Entry/add sizing is not the same as close sizing:** both keep branches size from `_copy_notional` then force EXIT to the full sleeve (`keep/...:2353-2363, 2412-2440`). Live retains fixed/proportional notional sizing for entry/add and introduces leader equity, follower exposure/caps, fresh pricing, and exposure-state logic in the enlarged builder (`ad532...:4296-4524, 4660-4819`). This is an additional difference to the June build, but it does not change the sleeve-based classification rule itself.

**Forensic implication:** the 2026-12-05 rows below are already EXITs in audit (not new shorts). The 2026-12-07 duplicate-close incident is separately consistent with the live idempotency/cap behavior: pending-exit dedupe is keyed by `(sleeve_id, intent_id)`, so distinct fill-derived intent IDs are not suppressed (`:6934-6951`); normal close sizing reads the current sleeve, while the `ledger_may_lag` branch uses durable fill-proven ownership (`:6665-6682, 6700-6707`). Four distinct intents could each retain a stale fill-proven cap while audit copy-poll updates lagged.

## B. Convergence live-sending commit and kill flag

`git log -S start_convergence_thread` identifies `4fceef044459a8957441ac976a49c3e1995e9a37`, parent `cff92fa18622de23b7849edade17be9e7fd20e79`, authored and committed 2026-10-10 08:16:13Z by Claude (`noreply@anthropic.com`). Subject: “Engine: never lose a leader exit, close dust, send busy leaders' fixed copies as fewer orders”. The body says the convergence thread runs “while armed,” verifies the leader flat/opposite-side on two reads and closes via normal leader-close path; also describes sub-$10 reduce-only closes and merging fixed fills. This commit is the `start_convergence_thread` introduction; live wiring is at `ad532...:_archive/hl_stage2/HL_Live_Copy_Service_Core.py:12519-12540`.

The commit body itself cites no Boss ruling and has no PR number. No PR association could be established from the local commit metadata/available refs in this read-only pass; PR is therefore **not verified**, not guessed. The code contains other Boss-annotated close policies but these do not prove a ruling authorizing this particular convergence live-send change.

`convergence_order_authority_kill` is **absent**: no occurrence in the ad532 source tree or the audited run's `hl_live_copy_audit_testnet/live_config.json`. Consequently there is no live-config value to report; it was not set true or false there because the field does not exist in that config.

## C. The 0x8067 BTC short of -0.00462: both origins?

**Finding: the 2026-12-07 oversell is the direct, row-proven origin of the recorded -0.00462 sleeve. The 2026-12-05 sell-as-new-short story is not supported by the contemporaneous intent/fill rows; it describes close sells that reduced a long sleeve.** Both windows contain sells, but the evidence does not make both stories causal origins of this short.

### 2026-12-05 window — sells were classified as closes

In `append_only/order_intents.csv`, lines 943-947 are 0x8067 BTC SELL intents at 03:22:18, 03:24:21, 03:26:10, 03:27:36. They carry `notes=lifecycle=EXIT`, `reduce_only_intended=True`, positive `wallet_position_before` (0.00414, 0.00414, 0.00364, 0.00334), and the wallet-specific `...::BTC` sleeve. The last two summarize merged leader fills; no intent says ENTRY/ADD or SHORT. In `live_fills.csv` lines 87-89, exchange-order-id matched SELL fills move the sleeve 0.00414 → 0.00364 → 0.00334 → 0.00254, all still long. The matching exchange IDs are 66537155535, 66537261081, and 66537337653. Those rows contradict the “booked as a new short” description for this window.

### 2026-12-07 window — four fills caused the short

`append_only/send_attempts.csv` lines 468-475 show four separate SELL close attempts, each `copy_size=0.00154`, and four distinct intent IDs / exchange order IDs:

- line 469: intent `cdbc117e548436e3c1d369b8e9c9521d`, OID 66726096464, filled 20:00:26.492;
- line 471: intent `768102b097b2840aec9287521fdd5769`, OID 66726096945, filled 20:00:27.819;
- line 473: intent `751831d8a161870824da33d27e626578`, OID 66726099100, filled 20:00:29.870;
- line 475: intent `6729fc9c86ddca3fef0c3eaef072c808`, OID 66726100015, filled 20:00:31.552.

The `live_fills.csv` transitions at lines 150-154 corroborate the result: +0.00154 → 0.0 → -0.00115 → -0.00154 → -0.00308 → -0.00462, keyed to those exact OIDs. (The first close fills more than the then-reported +0.00154 due to delayed/catch-up quantities; the key fact is three further full-0.00154 sells followed the first.) Four orders total 0.00616 BTC sold against 0.00154 BTC owned, leaving -0.00462 BTC.

`reconciliation.csv` lines 88476, 88478, 88480, 88488 mark the respective intents `CLOSE_RETRY_SENT`; lines 88483-88489 record their fills. Earlier lines 88431-88468 show pending-exit guard activity against the same first intent, not a global one-close-per-sleeve lock. The guard implementation explicitly compares the same `intent_id` after lookup (`ad532...:6934-6951`); different intents can pass. `_close_wire_plan` has a ledger-lag path at `:6678-6682, 6700-6707`; unlike the non-lag branch, it limits to fill-proven owned quantity rather than the refreshed sleeve ledger. This explains how stale proof and sequential fill-poll lag can allow repeated sleeve-sized sells, despite the same-order guard.

## Evidence boundary

The live checkout was only read through Git objects and local audit CSV/config fields. No live service was contacted, no engine state was changed, and no orders were placed. This report is source/audit analysis, not a claim that the engine was tested or that external exchange state was queried.
