# Boss rules R1 to R19: invariant coverage on integ/lanes-20261211-r2

Branch base: `integ/lanes-20261211-r2` at `675cfe0e`. Suite run: `pytest --ignore=_archive`, Hermes Python 3.11: 3 failed (pre-existing: test_core_hash_pin, two Windows process-lock tests), 179 passed, 3 skipped.

**Limits:** this is a first pass by test name only. No test body has been opened, so no row is verified. Per-leader coverage is not checked for any row. Tests under `_archive/` are excluded from the suite, so a rule covered only there is marked as not run.

| Rule | Summary | Candidate tests (by name) | Suite | Per-leader coverage | Status |
|---|---|---|---|---|---|
| R1 | Leader close always gets a follower close; not blocked by caps, margin, liquidity, cooldown, tolerance, CLO | none found by name | not run | none | UNCOVERED |
| R2 | A close beats an entry | test_wallet_alias_identity_eligibility::test_owned_close_is_written_as_an_intent_before_the_admission_gate | pass | not checked | UNVERIFIED, candidate |
| R3 | Pure close needs no extra margin; reduce-only split first | none found by name | not run | none | UNCOVERED |
| R4 | Refused close rests at leader price; orphan guard queues close | test_wallet_alias_identity_eligibility::test_held_entry_is_read_back_after_restart; test_restored_entry_is_sent_once_and_the_file_clears; test_core_invariants::test_inv13_restart_snapshot_creates_no_trade_authority | pass | not checked | UNVERIFIED, candidates |
| R5 | Close sends fill-proven owned size, capped by sleeve; no ownership record: send nothing and alert | test_wallet_alias_identity_eligibility::test_unreadable_send_history_fails_closed; test_wallet013_account_identity::test_alias_gate_does_not_hold_an_owned_close_intent | pass | not checked | UNVERIFIED, candidates |
| R6 | User-owned coins traded too; never adopt or close Boss's own sleeve | none found by name | not run | none | UNCOVERED |
| R7 | Max 10 websocket wallets; 11th rejected; extra wallets poll; retired labelled exiting | none found by name | not run | none | UNCOVERED |
| R8 | Liquidity filter skips before send; never blocks closes | none found by name | not run | none | UNCOVERED |
| R9 | Every perp except spot; a skip needs an approved rule or named reason | test_wallet_alias_identity_eligibility::test_resend_is_skipped_when_the_intent_already_has_a_send_row (different rule; name match only) | pass | not checked | UNCOVERED for the rule as stated |
| R10 | Fresh follower mid no older than 5s else no order; slippage 0.2% | test_blind_engine_red::test_stale_snapshot_turns_banner_red_and_alerts_once_until_clear; test_engine_watchdog::test_banner_red_when_status_stale (both cover the banner, not the order gate) | pass | not checked | PARTIAL: 5s order gate and 0.2% slippage uncovered |
| R11 | Missed entry: take within tolerance, else rest at leader price; no clock expiry | test_cert_scripts::test_missed_fill_fails | pass | not checked | UNVERIFIED, candidate |
| R12 | Netting like the exchange, per-leader attribution | none found by name | not run | none | UNCOVERED |
| R13 | Mainnet liquidation parity or better, else skip | test_cert_scripts::test_parity_holds | pass | not checked | UNVERIFIED, candidate |
| R14 | Close flip sized as leader; close whole asset if no other sleeve | none found by name | not run | none | UNCOVERED |
| R15 | No engine dust left when asset goes flat | none found by name | not run | none | UNCOVERED |
| R16 | Detection to exchange reply 2s or less | none found by name | not run | none | UNCOVERED |
| R17 | Every leader fill ends in a named outcome; unresolved = 0; idempotent | test_wallet_alias_identity_eligibility::test_held_entry_waits_while_the_alias_is_unresolved | pass | not checked | UNVERIFIED, candidate |
| R18 | 429 never pauses entries or flips wallet modes; watchdogs only alert | none found by name | not run | none | UNCOVERED |
| R19 | Mainnet only on Boss's word | none found by name | n/a | none | UNCOVERED (a gate, not a test) |

Status key: UNCOVERED = no test found by name. UNVERIFIED, candidate = a name suggests coverage, body not opened. PARTIAL = part of the rule is covered by a name match.
