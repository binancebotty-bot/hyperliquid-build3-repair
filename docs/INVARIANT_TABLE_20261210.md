# Invariant table, 10 Dec 2026 (final head: claude/flip-settle-alert-20261210 @ a23990b1)

Source rules: `ops/BOSS_RULES_CHECKLIST.md` (project files) and `certification/MASTER_PRODUCT_INVARIANTS_AND_CERTIFICATION.md`.
Test location: `_archive/hl_stage2/`. Core `HL_Live_Copy_Service_Core.py` SHA-256 `76d0241ea7cc0c3432ec36ece287b81d48220e186d5efec937b6169a7d8fd8e6` (unchanged by this batch).

Run: each named file was run in its own process, with temp `HL_LIVE_CONFIG_FILE`, `HL_LIVE_AUDIT_DIR` and `HL_LIVE_SOURCE_FILLS`,
`HL_LIVE_ENV_FILE=/nonexistent`, and Telegram and GitHub env blank. Pytest files ran with `python -m pytest <file>`,
script files with `python -u <file>`. Exit 0 plus no FAIL line in the log means PASS for that file.

Result on a23990b1: 70 of 70 named files exit 0. No log contains a FAIL line or a traceback.
The previous version of this table was built on `integ/fix-harness-20261210`, where 35 rows were FAIL. Those rows pass on this head.
I have not established why the result changed, so treat the old FAIL rows as stale until someone bisects them.

Scope of a PASS: the named file exits 0 with no FAIL line. A rule covered only in part is marked PARTIAL. A rule with no test,
or with a test that does not assert it, is a GAP. Nothing here is a mainnet certification.

## Closes

| Boss rule | Named test | Status |
|---|---|---|
| A leader close is never blocked by caps, margin, liquidity, tolerance or CLO (28 Oct 13:47Z) | `test_core_c01_close_no_mid`, `test_core_run5_close_safety` | PASS |
| A close beats an entry (28 Oct 13:54Z) | `test_c2_close_before_entry_20261208` | PASS |
| Pure close needs no extra margin; close does not depend on headroom (28 Oct 13:47Z) | `test_core_no_headroom_dependency` | PASS |
| A refused close rests at leader price and stays owed until flat (orphan guard) | `test_core_owed_close_queue`, `test_close_through_book_escalate_red`, `test_owed_flat_sweep_red` | PASS |
| Send-off exit stays owed across restart | `test_core_send_off_exit_owed_restart` | PASS |
| Close sends owned size, not clamped to net; sole-sleeve close is not clamped (18 Nov 13:10Z) | `test_close_boss_rulings` | PASS |
| No ownership record: send nothing and alert; held close re-sent once ownership appears (line 9) | `test_close_held_no_ownership` | PASS |
| Close never exceeds the leader's own opened quantity (sleeve cap only, 12-07 14:19Z) | `test_replay_close_sleeve_cap`, `test_close_sleeve_cap_red`, `test_close_inflight_four_closes` | PASS |
| Close flip: send as leader sized; close whole asset if no other sleeve (30 Oct 11:41Z) | `test_c14_flat_flip_trim_20261208`, `test_flip_settle_record_20261210` | PASS |
| Closes are not tolerance-gated (checklist line 5) | `test_close_tolerance_20261208` | PASS |
| Dust: sub-minimum sent only as a whole-position reduce-only exit (29 Oct 16:10Z) | `test_core_dust_rules`, `test_dust_close_carry_red` | PASS |
| Unreadable D1/D2 settings fail loud; close still sends in degraded mode | `test_d1_closes_only_degraded_20261208` | PASS |
| A close with a missing follower mid is never rejected | `test_core_c01_close_no_mid`, `test_close_missing_follower_mid` | PASS |
| Critical close rows reach the banner and the Telegram monitor (12-07 20:52Z) | `test_critical_close_alert_red`, `test_monitor_alert_proof` | PASS |
| Flip close counts as settled only after its settlement is durably written (Dash, PR #8 7579623422) | `test_flip_durable_settle_20261210`, `test_flip_open_held_durable_20261210` | PASS |
| Audit-lock exhaustion holds a close and requeues it; one audit row per outage | `test_close_audit_requeue_20261210`, `test_audit_outage_one_row_20261210`, `test_audit_lock_exhausted_20261210` | PASS |

## Ownership and per-leader sleeves

| Boss rule | Named test | Status |
|---|---|---|
| Per-leader ledger: each leader's sleeve is its own; coin-level proof is not enough (12-08 09:12Z) | `test_core_per_leader_ledger`, `test_leader_ownership_invariant` | PASS |
| Ownership rows and sleeve rows are written per leader | `test_ownership_sleeve_rows`, `test_ownership_rows_20261208` | PASS |
| Ownership alarm fires instantly when a sleeve and a leader disagree | `test_ownership_alarm_instant` | PASS |
| Engine never adopts or closes positions it did not open | `test_known_external_position` | PARTIAL: asserts external positions are not mismatches. Does not test that the engine never closes them. |
| User-owned coins are traded if the leader trades them (28 Oct 14:31Z) | none | GAP. The rule and `test_known_external_position` disagree. Needs a Boss ruling before a test is written. |
| Leader fill of an owned sleeve after a restart keeps its sleeve | `test_owned_sleeve_survival_b4i11_20261208` | PASS |
| Recovery placement records the same attempt identity as the normal send path | `test_recovery_record_identity_20261210` | PASS |

## Netting and entry rules

| Boss rule | Named test | Status |
|---|---|---|
| Netting: opposite leaders net; opposite entries never skipped ("Let them net", 9 Oct) | `test_core_run3_fixes` (N8, N2-N9) | PASS |
| Missed entry: within tolerance take at once, beyond tolerance one limit at leader price with a diff row (ENG-017) | `test_core_run3_fixes` (S2 group), `test_core_missed_entry_rule` | PASS |
| Entry needs a fresh follower mid (5 s), else no order (OD-01) | none direct | GAP: no test asserts the 5 s bound |
| Mainnet liquidation parity or better; ours further from mark than the leader's, or skip (21 Oct 12:36Z) | `test_liq_parity_class`, `test_liq_equity_projection`, `test_core_liq_parity` | PASS |
| Liquidity filter skips entries and adds only; never blocks closes (24 Oct 17:44 UK) | `test_inv_liquidity_gate_20261209`, `test_core_liquidity_gate` | PASS. Testnet floor is $1,000, not the 3,000 threshold in the checklist. |
| XYZ entries and adds fail closed when the XYZ read fails; closes unaffected | `test_xyz_entry_fail_closed`, `test_xyz_gate_and_fetch`, `test_xyz_liquidity_dex_aware_red` | PASS |
| Scope: every perp the leader trades, except spot (25 Oct 11:00 UK) | `test_core_dex_scope_and_ui_truth` | PASS |
| Wallet cap of 10 websockets; the 11th is rejected loudly; never raise the cap (28 Oct 09:11Z) | `test_core_ws_pool_and_slots` | PARTIAL: slot ranking and pool tested. The 11th-wallet rejection is not asserted. |

## Replay

| Boss rule | Named test | Status |
|---|---|---|
| Every leader fill ends as copied, replayed, limit plus diff, or a named skip; no silent drop | `test_core_no_silent_fill`, `test_core_outage_defer` | PASS |
| Missed fills of any age are replayed from the durable cursor (12-07 ruling) | `test_core_missed_fills_any_age`, `test_seed_b_any_age_replay` | PASS |
| Missed fills of any age: 10-day case with no cursor sends the owned close | `test_core_missed_fill_10d_no_cursor_20261208` | PASS |
| Outage replay: each fill handled once, cursor advances only after all handled | `test_core_outage_replay` | PASS |
| Stale WS snapshot copy is deferred to the cursor poll, once, never terminal | `test_soak_f1_f2`, `test_core_stale_snapshot_replay` | PASS |
| Pre-enable history stays silent (no rows, cursor only) | `test_pre_start_silent`, `test_pre_start_batch_silent`, `test_pre_enable_uses_enabled_at` | PASS |
| Replay does not re-send a fill already handled (idempotent) | `test_core_flip_real_dedupe`, `test_core_crash_recovery_real_dedupe` | PASS |
| Merged leader fills are one intent naming all merged fills | `test_core_run4_fixes` (Q2) | PASS |
| Leader poll cursor is durable across restart | `test_core_r1_cursor`, `test_core_copy_cursor_recovery` | PASS |

## Send

| Boss rule | Named test | Status |
|---|---|---|
| One exchange order call site only | `test_single_exchange_order_callsite` | PASS |
| Send switch OFF sends nothing; CLOSE ONLY allows reductions only | `test_send_switch_rows_20261208`, `test_core_send_mode_fails_closed`, `test_send_mode_resolver_parity` | PASS |
| Sending is OFF until the operator arms it; restarts do not auto-arm | `test_core_send_mode_fails_closed`, `test_close_unproven_start_send_off` | PASS |
| 429 never pauses later entries or flips modes (checklist D) | `test_c18_429_no_pause` | PASS |
| Parallel send workers, one coin in order on one worker, pacing only serialised | `test_core_run3_fixes` (S1, K groups), `test_core_slot_reservation_pacing` | PASS |
| Send lock does not block other files | `test_core_send_lock_isolation` | PASS |
| Order pacing and owed contract | `test_core_order_pacing_owed_contract` | PASS |
| Standing close guard: lag-with-nothing-to-close skips | `test_core_standing_close_guard` | PASS |
| Latency: leader fill to live fill attributed to leader timestamp | `test_core_live_fill_latency` | PASS (attribution, 10 checks) |
| Latency budget: fill-to-ack p90 under 2 s | `test_hotpath_replay_bench` | PARTIAL: default gate PASS. One default run measured fill-to-ack p90 2436 ms against the 2000 ms target. The strict gate (`HL_BENCH_STRICT=1`) was not run, so it is not shown to pass. |
| Screen and UI truth: sender status and state folder match the network | `test_core_network_and_global_controls`, `test_screen_run4` | PASS |
| Mainnet only on the operator's word | none | GAP. No test asserts it. |

## Gaps found while building this table

1. User-owned coins: the rule (28 Oct 14:31Z) and `test_known_external_position` disagree. Boss must rule.
2. Fresh follower mid (5 s): no test asserts the bound.
3. Mainnet-only-on-word: no test asserts it.
4. Wallet cap of 10: the 11th-wallet rejection is not asserted.
5. Latency budget: the strict fill-to-ack gate is not shown to pass (one default run measured 2436 ms p90).
6. Network isolation: in a first run, before the UI test dependency was installed, the proxy refused 16 connections to a testnet host from within this run. A second run of the same 70 files, with the dependency installed, showed no refusal. I did not identify which file made the first call. Re-check with the network log before trusting the isolation claim for those files.
7. Scope of this table: only the 70 files it names were run on this head. The other archived test files were not run here.


## Coder B matrix gap closure ledger — 10 December 2026

Base `3b0dd7ec05cb59fd0219b79e62bffd1aa4366e64`; test source `765996b8d637e6b6b3ecf52867d01d841908e5df`. The complete invariant table above is retained, including its historical results. **No new PASS is claimed** until named test execution on the immutable candidate and independent review. No Core/UI production changes; no mainnet, no live keys, no physical engine startup.

| Invariant / documented gap | Named candidate / required evidence | New status |
|---|---|---|
| External inventory cannot confer authority over another leader's close | `test_external_inventory_does_not_give_unowned_leader_close_authority` (two leaders, same coin, external residual; checks no wire permission, zero close capacity, unchanged owned quantities) | UNVERIFIED; scoped close admission and sizing, not a full real send |
| User-owned coin trades if leader trades it | No new PASS: original table records conflicting rule; base `_pre_send_ownership_gate` and `_unowned_inventory_block` reject external inventory at coin level | BLOCKED: Boss ruling / gate lane integration required; don't turn this into a coin-level veto or adopt external quantity |
| OD-01 5-second fresh mid | `test_follower_mid_5000ms_inclusive_5001ms_rejected`; `test_entry_and_add_with_stale_mid_never_reach_order_boundary` | UNVERIFIED |
| Mainnet only on explicit operator confirmation | `test_mainnet_confirmation_required_at_start_and_physical_order`; `test_explicit_mainnet_flag_reaches_only_mocked_start_boundary` | UNVERIFIED; simulated policy variable only; flag does not authenticate the human |
| 11th active leader rejected loudly | `test_ten_active_leaders_allowed_eleventh_loudly_refused_before_engine` | UNVERIFIED; default cap only. Base `MAX_WALLETS` is an unclamped environment integer, so a configured cap >10 is a separate source defect; gate lane must reconcile hard cap |
| Fill-to-ack p90 <=2000ms | Existing `test_hotpath_replay_bench` / `BENCH_FILL_TO_ACK_P90_WITHIN_LIMIT` with `HL_BENCH_STRICT=1 HL_BENCH_TIME_SCALE=1 HL_BENCH_FILLS=300` | OPEN; historical 2436ms is not a PASS |
| Network isolation of original 70 files | Rerun all in isolated processes with blocked and logged socket/DNS attempts; identify the earlier 16 attempts | OPEN; new module has socket/DNS guard, not proof of the original 70 |
| Other archived files outside the 70 | Separate full archived inventory and isolated run; no extrapolation from named subset | OPEN |

Graphify report is stale (built from `81c394bd` and targets old service); GRAPHIFY_UNAVAILABLE locally. Exact source inspection covered follower_mid, _send_real, main, _place_order, ConfigManager.active_wallets, _pre_send_ownership_gate, _cap_close_wire_size, existing test fixtures and strict benchmark. Acceptance: exact named tests exit zero, no unexpected network attempts, no modified production source, full strict benchmark meets actual limits, and independent non-author review.

Execution command from _archive/hl_stage2: `python -m unittest -v test_matrix_gaps_20261210`. Fresh isolated testnet environment only, temporary paths, no real credentials. Hermes execution-only session `api_1796898591_b1b2c5ff` independently confirmed remote test SHA and started checkout; Windows full checkout hit invalid tracked paths. No test result yet. Use a disposable sparse/exported checkout of exact required tracked source if safe; do not edit live checkout. Independent verifier to report raw commands, named outcomes, exit code, network-attempt log, exact SHA on PR #8.
