# Per-invariant table: closes, ownership, replay, send

Head: fix/review-return-20261210 @ 7dedffaf (base for this docs branch). Core SHA-256 a1f0b910… (unchanged in this step).
Scope: closes, ownership, replay and send. Ownership is per-leader (leader wallet plus canonical coin), never coin-level.

**Source:** `/mnt/project-files/ops/BOSS_RULES_CHECKLIST.md` (119 lines, built 30 Oct 2026; read in full this pass). Newer Boss rulings in `certification/MASTER_PRODUCT_INVARIANTS_AND_CERTIFICATION.md` §10 and relay rulings win over older checklist lines (checklist line 9 is superseded on sizing by the 12-07 sleeve-cap ruling). Rows marked "relay" come from coordinator relays.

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

## Checklist re-map (lines 5 and 21 included)

| Checklist line | Rule | Covered by | Status |
|---|---|---|---|
| L5 | Leader close always gets a follower close; never blocked by caps, margin, liquidity filter, cooldown, tolerance or CLO | C5 (tolerance not built), C14 (CLO) | GAP: tolerance block on closes not proven absent; no test asserts a close bypasses tolerance |
| L5 | Close beats an entry | none in this set | GAP (C2 flip/entry ordering test not mapped) |
| L7 | Pure close needs no extra margin; reduce-only part first, remainder as entry | none in this set | GAP |
| L8 | Refused close rests at leader price, stays red until flat; orphan guard queues close | C6, C12 | PARTIAL: settle tests cover rest/retry, orphan guard not tested here |
| L9 | Close not reduce-only except exchange-required; sends fill-proven owned size, not clamped to exchange net | C1, C2, C3 | PASS for owned cap; reduce-only-on-wire GAP (C3) |
| L9 | No ownership record: send nothing and alert | C4 (keeps balance and writes loud row, no send) | PASS (3) |
| L10 | User-owned coins: traded if leader trades; never adopt or close Boss's sleeve | O6 | PARTIAL |
| L11 | Wallet cap 10; 11th websocket wallet rejected loudly; beyond ten polling | OD-14 | GAP: not tested here |
| L12 | Liquidity filter never blocks closes or reductions | none in this set | GAP |
| L13 | Scope: every perp the leader trades except spot | none in this set | GAP |
| L14 | Entry price: fresh follower mid no older than 5 s, else no order; slippage 0.2% | S6 | GAP |
| L15 | Missed entry: same/better or within tolerance take, else limit at leader price and diff; no clock expiry | R4, R5 (`test_core_missed_entry_rule` 89) | PASS for diff/limit; no-clock-expiry not asserted |
| L16 | Netting like exchange, per-leader attribution, never skip opposite entries | `test_core_per_leader_ledger` (3) | PARTIAL |
| L17 | Mainnet liquidation parity or better | S2 (`test_core_liq_parity` 10) | PASS (testnet) |
| L18 | Close flip: send as leader sized; if no other sleeve, close whole asset | C8 (flip residuals 7) | PARTIAL: whole-asset close not asserted |
| L19 | Dust: no engine dust when asset flat on exchange | C10 (owed flat sweep 9) | PARTIAL |
| L20 | Speed: detection to exchange reply 2 s or less | §10 latency; p90 ~1.9-2.3 s, not re-run | NOT PROVEN |
| L21 | Replay: every leader fill ends as copied, replayed, limit plus diff, or named skip; idempotent; UNRESOLVED must be 0 | R1, R2, R3, R8 | PARTIAL: UNRESOLVED=0 is not asserted by any test in this set (GAP) |
| L23 | 429 rate limits never pause entries or flip wallet modes | `test_t1..` 429 fix (C18) not in this set | GAP |
| L24 | Mainnet only on Boss's word | none (policy) | policy, not testable here |

**Lines 5 and 21 in summary:** L5 (closes never blocked by tolerance) is the largest gap and is the tolerance lane. L21 (UNRESOLVED = 0) has no test that asserts the count; that is a new gap.
