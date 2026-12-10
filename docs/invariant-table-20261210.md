# Per-invariant table: closes, ownership, replay, send

Head: fix/review-return-20261210 @ 7dedffaf (base for this docs branch). Core SHA-256 a1f0b910… (unchanged in this step).
Scope: closes, ownership, replay and send. Ownership is per-leader (leader wallet plus canonical coin), never coin-level.

**Source note:** `ops/BOSS_RULES_CHECKLIST.md` is NOT in this repository (no such file; `git ls-files` finds none). The rules below come from the master contract `certification/MASTER_PRODUCT_INVARIANTS_AND_CERTIFICATION.md` §5, §6 and §10, and from the rulings quoted in the coordinator relays. Where a rule could only be taken from a relay, it is marked "relay".

**Status key:** PASS = test file run in this session with the result shown (per-file, headless, temp config). GAP = no passing test that proves the rule. NOT RUN = a test exists but was not run for this table.

## Closes

| # | Rule | Source | Named test(s) | Status |
|---|------|--------|---------------|--------|
| C1 | Close size never exceeds the leader's own opened quantity (sleeve cap, per-leader) | §10 (12-07 ruling) | `_archive/hl_stage2/test_close_inflight_sleeve_cap.py`; `test_pending_close_sleeve_owned_20261210.py` (6) | PASS (1; 6) |
| C2 | Owned close size is per-leader fill-proven, a second leader's fills on the same coin do not raise it | relay 06:30Z | `test_owned_per_leader_20261210.py::test_second_leader_same_coin_does_not_raise_owned`, `::test_other_leaders_fills_alone_prove_nothing_owned` | PASS (2) |
| C3 | Close sent without reduce-only (reduce-only only where exchange requires) | §10 | none that asserts the flag on the wire for every close path | GAP (not proven across paths) |
| C4 | Close with unknown ownership keeps the balance and writes a loud, rate-limited row | relay | `test_close_ownership_unknown_retry_20261210.py` (3) | PASS (3) |
| C5 | Closes are not blocked by price tolerance; a close is never held for adverse diff | Boss 12-08 tolerance ruling; checklist line 5 (relay) | none for the full tolerance rule | GAP. Tolerance rule (OPEN within = send; CLOSE outside+loss = rest LIMIT at leader price + alert; never-closes = periodic alert) is not built and not tested |
| C6 | Standing (resting) close guard: cancel when target, sleeve or position changes, or after 300 s | §10 | `test_settle_replay_20261210.py::test_cancelled_standing_close_releases_its_remainder_reservation` and related | PASS (13 in file) for release; 300 s age cancel NOT PROVEN |
| C7 | Resting close race: 12 of 12 scenarios | §10 | `test_resting_close_race_20261210.py` | PASS (12/12, script) |
| C8 | Flip and open residuals handled | §5 | `test_flip_open_residuals_20261210.py` (7) | PASS (7) |
| C9 | Minimum-notional uplift on exits | §5 | `test_exit_min_notional_uplift.py` | PASS (12/12, script) |
| C10 | Owed-close flat sweep and ledger repair | relay 12-07 | `test_owed_flat_sweep_red.py` (9), `test_flat_account_critical_ledger_repair_red.py` (3) | PASS (9; 3) |
| C11 | Close reservations fail closed (never aged out or dropped on flat read) | relay (pacing ruling) | `test_settle_replay_20261210.py` (13) | PASS (13) |
| C12 | Unreadable fills do not block other closes; retry bounded at cap 12; CRITICAL alert after repeats | relay | `test_settle_replay_20261210.py::test_unreadable_fills_do_not_block_other_closes`, `::test_unreadable_fills_retry_is_bounded_and_stops_cancelling`, `::test_unreadable_fills_raise_a_visible_critical_alert_after_repeats` | PASS (included in 13) |
| C13 | A close with no sleeve is silent; fills from before a wallet was enabled are silent | Boss ruling | `test_core_per_leader_ledger.py` (3) | PARTIAL: pre-enable silence test not run here |
| C14 | CLOSE ONLY allows reductions only (leader side); sending OFF sends nothing | §10 (12 Oct) and checklist | `test_send_on_vs_off_order.py` (2), `test_close_unproven_start_send_off.py` (5) | PASS (2; 5) |
| C15 | Closes flagged CRITICAL reach the UI banner and integrity list | Boss 12-07 | `test_critical_close_alert_red.py` (5) | PASS (5) |
| C16 | Persist loss before ack on crash | §5 | `test_core_crash_loss_persist_before_ack.py` (17) | PASS (17) |
| C17 | Timed close retry | §5 | `test_core_timed_close_retry.py` (3) | PASS (3) |

## Ownership

| # | Rule | Source | Named test(s) | Status |
|---|------|--------|---------------|--------|
| O1 | Ownership is per-leader sleeve; a second leader on the same coin proves nothing for leader A | §10, relay 06:30Z | `test_owned_per_leader_20261210.py` (2); `test_ownership_rows_20261208.py` (3); `test_core_per_leader_ledger.py` (3) | PASS (2; 3; 3) |
| O2 | Sleeve rows and ownership ledger rows are written and consistent | §5 | `test_ownership_sleeve_rows.py` | PASS (17/17, script) |
| O3 | Ledger lag path may pass fill-proven owned size; it may not exceed the sleeve | relay | sleeve-overflow via lag path is an OPEN decision; `test_lag_owned_cap_red` was removed with the reverted cap | GAP / OPEN DECISION |
| O4 | Coin-level ownership proof is never accepted | Boss 12-08 | `test_owned_per_leader_20261210.py` covers the two-leader case only; no test for the phantom-sleeve scenario | PARTIAL |
| O5 | Per-leader sleeve vs leader's real position checked hourly and in engine (fail loud) | Boss 12-08 | not in this test set | GAP |
| O6 | Engine never adopts or closes a position it did not open | project instructions | `test_xyz_entry_fail_closed.py` (5) covers XYZ entry only | PARTIAL |

## Replay and fills

| # | Rule | Source | Named test(s) | Status |
|---|------|--------|---------------|--------|
| R1 | Missed fills in an outage are replayed from durable cursor at any age | Boss 12-07 | `test_core_outage_replay.py` (17) | PASS (17) for the test set; the any-age replay code path is NOT separately proven (memory notes ENG-017 M6 open, M7 stale) |
| R2 | Held fills are never dropped or made terminal | relay | `test_settle_replay_20261210.py` transfer tests (`test_transfer_refused_keeps_full_original_protection`, `test_transfer_crash_during_write_keeps_original_on_disk_and_in_memory`) | PASS (in 13) |
| R3 | Stale or duplicate fill does not withdraw resting entries | relay | `test_settle_replay_20261210.py::test_stale_fill_does_not_withdraw_resting_entries`, `::test_duplicate_fill_does_not_withdraw_resting_entries` | PASS (in 13) |
| R4 | Missed leader entry: taken within tolerance, else diff reported and LIMIT at desired price | §5 (owner decision) | `test_core_missed_entry_rule.py` (89) | PASS (89) |
| R5 | Entry filled after leader reduce is flagged | relay | `test_core_missed_entry_rule.py` (R7) | PASS (in 89) |
| R6 | Copy-poll stamp must match snapshot id, else COPY_POLL_STALE | health lane | fixtures seeded in `test_core_dex_scope_and_ui_truth.py` (41/41 earlier) and `test_t1a_cloid_pending_row.py` (14) | NOT RUN in this table; PASS in earlier sweep |
| R7 | Snapshot blind (no HL_USER_WALLET) must be loud | Boss 12-07 | none in this set | GAP in this table |
| R8 | Settle background recovery clears holds only when every attempt is terminal | relay | `test_settle_replay_20261210.py::test_recovery_releases_only_when_every_attempt_is_terminal` and `::test_recovery_checks_every_attempt_not_only_latest` | PASS (in 13) |

## Send

| # | Rule | Source | Named test(s) | Status |
|---|------|--------|---------------|--------|
| S1 | Send switch OFF means nothing is sent | project instructions | `test_send_on_vs_off_order.py` (2); `test_core_send_switch_off_info_reads.py` (1) | PASS |
| S2 | Liquidation parity is strict (mainnet) | checklist, project memory | `test_core_liq_parity.py` (10) | PASS (10) |
| S3 | Wallet admission: enabled wallet must resolve sender alias | relay (wallet4 ruling) | `certification/test_wallet4_sender_admission.py` (5 reported earlier, not re-run here) | NOT RUN in this table |
| S4 | Pre-enable fills are silent (dedupe.pre_enable before admission hold) | relay | no test run in this table | NOT RUN |
| S5 | XYZ entries fail closed when unreadable | relay | `test_xyz_entry_fail_closed.py` (5) | PASS (5) |
| S6 | Entry priced from fresh follower mid at most 5 s old; no fresh mid means no order | §5 | none in this set | GAP in this table |
| S7 | Exactly-once send, reservation before send | §5 | none in this set | GAP in this table |

## Not built or not proven (honest list)

- Tolerance rule for closes (C5), including the periodic never-closes alert.
- Global controls: three of eight not enforced (OD-06). Daily loss limit (OD-07) open.
- 10-wallet cap silently truncates leader subscription (OD-14), not tested here.
- 300 s standing-close age cancel (C6) not proven.
- Stale-snapshot blind-engine loudness (R7) not tested in this set.
- Reduce-only on the wire (C3) not asserted for all close paths.
- Mainnet cutover reset (10000 floor) is by hand, not tested.

## Run evidence

Each file run per-file, headless, `HL_LIVE_CONFIG_FILE` set to a temp config, Telegram and GitHub env blanked. Pytest files via `python3 -m pytest -q`; script-style files via `python3 -I <file>`; exit code 0 counts as pass.
