# Invariant table — 10 December 2026

Historical PASS results below are reported by the original author on a23990b1, NOT newly executed by Coder B. Controller correction RC-a868cea3 supersedes the mid-age and blocklist rules; revised cases remain UNVERIFIED until host raw evidence and independent review.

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
| Close within header tolerance sends; outside and profitable sends; outside and loss rests at leader price with alert | `test_close_tolerance_20261208`; named per-leader cases in `test_matrix_gaps_20261210` below | UNVERIFIED on corrected rules |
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
| Engine never adopts or closes positions it did not open | `test_known_external_position`; per-leader external inventory cases below | UNVERIFIED on corrected rules |
| User-owned coins are traded if the leader trades them, without adopting or closing external inventory | `test_matrix_gaps_20261210` (per-leader) | UNVERIFIED; base coin-level refusal must be removed in gate lane |
| Leader fill of an owned sleeve after a restart keeps its sleeve | `test_owned_sleeve_survival_b4i11_20261208` | PASS |
| Recovery placement records the same attempt identity as the normal send path | `test_recovery_record_identity_20261210` | PASS |

## Netting and entry rules

| Boss rule | Named test | Status |
|---|---|---|
| Netting: opposite leaders net; opposite entries never skipped ("Let them net", 9 Oct) | `test_core_run3_fixes` (N8, N2-N9) | PASS |
| Missed entry: within tolerance take at once, beyond tolerance one limit at leader price with a diff row (ENG-017) | `test_core_run3_fixes` (S2 group), `test_core_missed_entry_rule` | PASS |
| Header max_close_adverse_diff_pct governs price tolerance; no accurate price fails loudly, never a timed rejection | `test_matrix_gaps_20261210` (named open and missing-price cases below) | UNVERIFIED; 5 s rule WITHDRAWN, not a gap |
| Mainnet liquidation parity or better; ours further from mark than the leader's, or skip (21 Oct 12:36Z) | `test_liq_parity_class`, `test_liq_equity_projection`, `test_core_liq_parity` | PASS |
| Liquidity filter skips entries and adds only; never blocks closes (24 Oct 17:44 UK) | `test_inv_liquidity_gate_20261209`, `test_core_liquidity_gate` | PASS. Testnet floor is $1,000, not the 3,000 threshold in the checklist. |
| XYZ entries and adds fail closed when the XYZ read fails; closes unaffected | `test_xyz_entry_fail_closed`, `test_xyz_gate_and_fetch`, `test_xyz_liquidity_dex_aware_red` | PASS |
| Scope: every perp the leader trades, except spot (25 Oct 11:00 UK) | `test_core_dex_scope_and_ui_truth` | PASS |
| Wallet cap of 10 websockets; the 11th is rejected loudly; never raise the cap (28 Oct 09:11Z) | `test_core_ws_pool_and_slots`; named startup and override cases below | UNVERIFIED; old pool test only partial |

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
| Latency budget: fill-to-ack p90 <= 2000 ms, with empty symbol blocklist and all fills reaching fake exchange | `test_hotpath_replay_bench` | UNVERIFIED; controller reports old p90 1944 ms, but 180 blocked fills make that result inapplicable to the corrected workload |
| Screen and UI truth: sender status and state folder match the network | `test_core_network_and_global_controls`, `test_screen_run4` | PASS |
| Mainnet only on explicit operator confirmation | `test_matrix_gaps_20261210` (simulated policy variable, actual endpoints remain testnet) | UNVERIFIED; runtime flag cannot establish human identity |



## Matrix closure ledger — RC-a868cea3

Base: `3b0dd7ec05cb59fd0219b79e62bffd1aa4366e64`. Test revision `8bbe07109cc8845b55fee86823c6da7dffaaee67`, all-send benchmark `c3b0f06408c4a88567158ab30d29fccfc61df3d1`, host runner `e1a44017d219de4d0d584e101c5cbe8e9fd88757`. Prior 5-second tests removed. All new cases are in `_archive/hl_stage2/test_matrix_gaps_20261210.py`; no production code changed. **Host execution and independent review pending; zero new PASS claims.**

| Invariant | Exact named test / evidence | Status |
|---|---|---|
| Open inside header tolerance | `test_open_within_header_tolerance_sends` | UNVERIFIED |
| Open better | `test_open_better_than_header_tolerance_sends` | UNVERIFIED |
| Open outside tolerance, alert + leader-price limit | `test_open_outside_header_tolerance_rests_leader_price_and_alerts` | UNVERIFIED |
| Close inside tolerance | `test_close_within_header_tolerance_sends_own_sleeve` | UNVERIFIED |
| Close outside tolerance in profit | `test_close_outside_tolerance_profitable_own_sleeve_sends` | UNVERIFIED; opposite PnL in second sleeve |
| Close outside tolerance at loss | `test_close_outside_tolerance_loss_own_sleeve_rests_and_alerts` | UNVERIFIED; opposite PnL in second sleeve |
| No accurate opening price | `test_no_accurate_open_price_fails_loudly_without_order` | UNVERIFIED |
| External inventory must not veto leader entry or be adopted | `test_user_owned_coin_does_not_veto_leader_entry_or_adopt_external_size` | UNVERIFIED; base gate conflicts |
| Owned close sends only own sleeve despite external inventory | `test_owned_close_with_external_inventory_sends_only_leaders_own_size` | UNVERIFIED; base gate conflicts |
| Unowned leader cannot close external inventory or second leader | `test_external_inventory_does_not_give_unowned_leader_close_authority` | UNVERIFIED |
| Explicit mainnet confirmation (offline simulation only) | `test_mainnet_confirmation_required_at_start_and_physical_order`, `test_explicit_mainnet_flag_reaches_only_mocked_start_boundary` | UNVERIFIED |
| Ten active leaders, eleventh loudly refused | `test_ten_active_leaders_allowed_eleventh_loudly_refused_before_engine` | UNVERIFIED |
| Environment override cannot raise hard cap | `test_environment_override_cannot_raise_hard_wallet_cap` | UNVERIFIED; base cap is unclamped |
| Empty blocklist workload and latency | `BENCH_ALL_FILLS_REACHED_FAKE_EXCHANGE`, `BENCH_ZERO_FILLS_BLOCKED_LOCALLY`, `BENCH_FILL_TO_ACK_P90_WITHIN_LIMIT`, `BENCH_STAGE_METRICS_COVER_ALL_FILLS` in `test_hotpath_replay_bench.py` | UNVERIFIED; 300 fills, strict, unscaled, no local block |
| Network isolation and remaining named/archived coverage | `tools/run_matrix_20261210.py`, per-file logs and network-attempt records | UNVERIFIED; original table reports 16 attempted testnet connections in first run; runner enumerates 77 distinct file references, versus historical claimed 70 |
| Independent non-author production source review | Exact integrated SHA, test output, and review verdict | OPEN |

### Source defects identified (handoff to production/gate lanes)

- Base `_send_real` uses marketable slippage bps rather than the header tolerance for entry decisions. New test deliberately uses 5 bps slippage and 1% header tolerance.
- Base `ManualLedger.apply_copy_fill` writes `avg_entry_px`, while close-profit logic in `_send_real` reads `entry_price`. Test books real ledger fills rather than injecting the erroneous field.
- Base `_pre_send_ownership_gate` vetoes external inventory at coin level. New tests use real per-leader ledger and actual send admission, with mocked exchange facts/wire only.
- Base `MAX_WALLETS` is an unrestricted environment integer; hard cap regression is intentionally not weakened.
- Graphify report is stale (`81c394bd`), GRAPHIFY_UNAVAILABLE locally; actual base paths inspected. No coding-lane edits to Core or UI.

### Reproducible host commands

Run only in a disposable checkout at the candidate or integrated SHA, with host-level outbound networking disabled (including non-Python children); the runner additionally installs a Python audit hook and logs DNS/socket attempts. No live credentials, no engine start. From repo root, at the runner commit shown above, the exact commands are:

```text
python tools/run_matrix_20261210.py --suite gaps --expect-sha e1a44017d219de4d0d584e101c5cbe8e9fd88757 --out ../matrix-gaps-e1a44017
python tools/run_matrix_20261210.py --suite bench --expect-sha e1a44017d219de4d0d584e101c5cbe8e9fd88757 --out ../matrix-bench-e1a44017
python tools/run_matrix_20261210.py --suite named --expect-sha e1a44017d219de4d0d584e101c5cbe8e9fd88757 --out ../matrix-named-e1a44017
python tools/run_matrix_20261210.py --suite archive --expect-sha e1a44017d219de4d0d584e101c5cbe8e9fd88757 --out ../matrix-archive-e1a44017
```

For later integrated candidates use that exact full SHA instead, with new output directories. Named runs include benchmark; archive includes named and new tests, so avoid redundant full runs when sufficient raw logs are available. Runner prints exact cwd and argv, saves unabridged file logs, per-file network log, and summary JSON; direct gap command from `_archive/hl_stage2` is `python -m unittest -v test_matrix_gaps_20261210`, direct benchmark is `python -u test_hotpath_replay_bench.py` with `HL_BENCH_STRICT=1 HL_BENCH_TIME_SCALE=1 HL_BENCH_FILLS=300` in the isolated environment. Runner reports evidence, not certification; script/pytest discovery and any non-named results must be independently reviewed.

Prior executor delivery was confirmed by history, but Windows checkout encountered invalid tracked paths; controller owns host execution now. No new runtime evidence obtained by Coder B. Host must supply raw names, outcome, p90, number of sends/blocked, environment/command and exact SHA before any row is upgraded.
