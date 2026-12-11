# Boss rules R1 to R19: invariant coverage on integ/lanes-20261211-r2

Branch: `integ/lanes-20261211-r2` at `675cfe0e`. Hermes Python 3.11, pinned interpreter not used for these runs.

**Scope of this pass:** each candidate test file was run on its own, including `_archive/`. The results below show whether candidate tests pass. They do not show per-leader coverage, because test bodies have not been read. Status "candidate passing" means a test name suggests coverage and the file passes. It does not mean the rule is verified.

**Regression found:** `_archive/hl_stage2/test_core_flip_real_dedupe.py::test_flip_fill_reaches_send_in_order_with_real_dedupe` fails on r2 (`AttributeError: 'LiveCopyCore' object has no attribute '_deferred_lock'`) and passes on base `3c76a4ff` (21 passed). The failure comes from Dash's flip R2 port (`e99703dc`), which uses `_deferred_lock` without initialising it in this test's core setup.

| Rule | Summary | Candidate test files and results | Per-leader checked | Status |
|---|---|---|---|---|
| R1 | Leader close always gets a follower close; never blocked by caps, margin, liquidity, cooldown, tolerance, CLO | test_close_inflight_sleeve_cap (1 pass); test_close_sleeve_cap_red (3 pass); test_close_tolerance_20261208 (11 pass) | no | PARTIAL: candidates pass; the "never blocked by margin, liquidity, cooldown, CLO" part not matched by any name |
| R2 | A close beats an entry | test_wallet_alias_identity_eligibility (20 pass, incl. owned close before admission gate) | no | PARTIAL: candidate passes |
| R3 | Pure close needs no extra margin; reduce-only split first | test_close_rows_behaviour_20261208 (5 pass, CR_RO_01 to 05); test_core_proportional_reduction (20 pass) | no | PARTIAL: candidates pass |
| R4 | Refused close rests at leader price; orphan guard queues close | test_wallet_alias_identity_eligibility (restart read-back, 20 pass); test_close_reservation_lifecycle_20261208 (14 pass) | no | PARTIAL: candidates pass |
| R5 | Close sends fill-proven owned size, capped by sleeve; no ownership record: send nothing and alert | test_lag_owned_cap_red (7 pass); test_gate5_owned_recovery (3 pass); test_pending_close_sleeve_owned_20261210 (6 pass); test_defer_cap_and_held_restart_20261210 (3 pass) | no | PARTIAL: candidates pass |
| R6 | User-owned coins traded too; never adopt or close Boss's own sleeve | test_known_external_entry_20261210 (2 pass); test_send_switch_rows_20261208 (30 pass, 2 skipped; includes ENG018) | no | PARTIAL: candidates pass |
| R7 | Max 10 websocket wallets; 11th rejected; extra wallets poll; retired labelled exiting | none real (test_dash_return_baseline4 matches the word "websocket" only) | no | GAP |
| R8 | Liquidity filter skips before send; never blocks closes | test_inv_liquidity_gate_20261209 (3 pass); test_send_switch_rows SW08 (in the 30 pass) | no | candidate passing |
| R9 | Every perp except spot; a skip needs an approved rule or named reason | none for the rule as stated (a resend-skip test matches the word "skip" only) | no | GAP |
| R10 | Fresh follower mid no older than 5s else no order; slippage 0.2% | stale-banner tests only (test_blind_engine_red, test_engine_watchdog); no order-gate test by name | no | GAP for the 5s order gate and 0.2% slippage |
| R11 | Missed entry: take within tolerance, else rest at leader price; no clock expiry | test_close_tolerance_20261208 (11 pass); test_open_outside_tolerance_alert_20261210 (2 pass); test_cert_scripts (18 pass) | no | PARTIAL: candidates pass |
| R12 | Netting like the exchange; per-leader attribution | test_close_rows_behaviour CR_RO_01 and CR_RO_04 (pass); test_liq_account_mode (8 pass) | no | PARTIAL: candidates pass |
| R13 | Mainnet liquidation parity or better, else skip | test_liq_parity_class (3 pass); test_cert_scripts test_parity_holds (pass) | no | candidate passing |
| R14 | Close flip sized as leader; close whole asset if no other sleeve | test_core_flip_real_dedupe: **FAILS on r2**, passes on base; test_core_proportional_reduction flip build (pass) | no | FAIL (regression) |
| R15 | No engine dust left when asset goes flat | none | no | GAP |
| R16 | Detection to exchange reply 2s or less | none (test_core_order_pacing mutation test matches "retry" only) | no | GAP |
| R17 | Every leader fill ends in a named outcome; unresolved = 0; idempotent | test_wallet_alias_identity_eligibility (unresolved waits, pass); test_close_reservation_lifecycle (14 pass) | no | PARTIAL: candidates pass |
| R18 | 429 never pauses entries or flips wallet modes; watchdogs only alert | test_c18_429_no_pause (2 pass); test_core_owed_debt_and_cooldown_20261211 (2 pass, 1 xfail); test_core_slot_reservation_pacing (6 pass) | no | PARTIAL: candidates pass; 1 xfail to review |
| R19 | Mainnet only on Boss's word | test_liq_account_mode (8 pass); test_settle_producers (18 pass) | no | PARTIAL: mainnet-gate candidates pass |

**GAP list for Dash's coders (write red-first tests):**
- R7: a websocket-wallet cap test (max 10; 11th rejected loudly; extra wallets poll; retired labelled "exiting").
- R9: a perp-coverage test (every perp except spot; a skip needs an approved rule or named reason).
- R10: an order-gate test (fresh follower mid no older than 5s, else no order; slippage 0.2%).
- R15: a dust test (no engine dust left when the asset goes flat on the exchange).
- R16: a detection-latency test (detection to exchange reply 2s or less).

**Regression for Dash's coders:** fix `test_core_flip_real_dedupe` (R14). It needs `_deferred_lock` set up in the core or the test fixture, as the base code does.

**Not done:** per-leader review of each PARTIAL and candidate row (reading test bodies), and the three `_archive` files that call `sys.exit` at import, which were excluded from runs.
