# Close / replay matrix row map (tests/close-rows-20261208)
Selected from certification/certification_matrix.json by 'close|exit|replay|owed|escalat|reduce-only|sleeve' in feature or expected_behaviour. 83 rows.
Status here = whether a test on this branch targets the row. None of the matrix IDs are mapped to a test yet; the tests on this branch use CR_RO_*, SG-RESEND-01 and the 10-day no-cursor replay test, which are not matrix IDs.
Matrix result is shown as found in the file, not re-verified.

| ID | Matrix result | Feature | Covered here |
|---|---|---|---|
| ENG-INV-08 | BLOCKED | Build 3 invariant 8 | no |
| ENG-INV-09 | BLOCKED | Build 3 invariant 9 | no |
| ENG-002 | FAIL | Proportional mode end-to-end | no |
| ENG-003 | NOT_TESTED | Fixed mode end-to-end | no |
| ENG-007 | NOT_TESTED | Restart / gap recovery | no |
| ENG-009 | NOT_TESTED | Event-lineage persistence rules | no |
| ENG-015 | NOT_TESTED | Sign flip handling | no |
| PRICE-005 | PASS | Reduction/close never trapped by entry protection | no |
| PRICE-008 | NOT_TESTED | Close adverse diff | no |
| ORD-002 | FAIL | reduce_only correctness | no |
| SET-002 | NOT_TESTED | Settlement on MASTER across all DEX scopes | no |
| SET-008 | NOT_TESTED | Testnet exit certification | no |
| RISK-004 | NOT_TESTED | Global control: Max per-order notional ($) | no |
| RISK-006 | PASS | Global control: Adverse close diff % | no |
| RISK-014 | NOT_TESTED | Stale/uncertain state containment | no |
| RISK-015 | PASS | Emergency close only where intended | no |
| UI-WALLET-001 | NOT_TESTED | Add a leader wallet | no |
| UI-WALLET-002 | NOT_TESTED | Remove / archive a leader wallet | no |
| UI-WALLET-005 | NOT_TESTED | Close-only a leader wallet (CLO) | no |
| UI-WALLET-006 | NOT_TESTED | Copy model proportional/fixed | no |
| UI-LCC-BTN-04 | NOT_TESTED | Command Centre button: Global Controls close | no |
| UI-LCC-WS-16 | NOT_TESTED | WS Health column: Last close/error | no |
| UI-SSOT-PAGE-01 | FAIL | Other page/endpoint: /wallet/{wallet} detail page (closed trades + actions table | no |
| LIFE-006 | NOT_TESTED | New-version cutover | no |
| LIFE-008 | NOT_TESTED | Configuration migration/compatibility | no |
| CTRL-I14 | NOT_TESTED | Mission Control I14: Controller closes tasks; Architect closes phases/projects | no |
| CTRL-I18 | NOT_TESTED | Mission Control I18: Fail closed | no |
| B4-I01 | NOT_TESTED | Build 4 I01 NO_COMMITTED_EVENT_HOLD | no |
| B4-I02 | NOT_TESTED | Build 4 I02 NO_POSITION_CATCHUP | no |
| B4-I04 | NOT_TESTED | Build 4 I04 NET_EVENT_RECOVERY | no |
| B4-I11 | NOT_TESTED | Build 4 I11 OWNED_SLEEVE_SURVIVAL | no |
| B4-I12 | NOT_TESTED | Build 4 I12 MODE_SEMANTICS | no |
| B4-I17 | NOT_TESTED | Build 4 I17 WALLET_ADD | no |
| B4-I18 | NOT_TESTED | Build 4 I18 WALLET_REMOVE | no |
| B4-I22 | NOT_TESTED | Build 4 I22 REDUCTION_CLOSE_NOT_TRAPPED | no |
| B4-I25 | NOT_TESTED | Build 4 I25 UNATTRIBUTED_EXPOSURE | no |
| B4-I26 | NOT_TESTED | Build 4 I26 INDEPENDENT_ORACLE_DISAGREEMENT | no |
| B4-R20 | NOT_TESTED | Historical regression R20 | no |
| B4-R24 | NOT_TESTED | Historical regression R24 | no |
| F-ARCH-004 | NOT_TESTED | FAILURES ARCH-004 no_continuous_desired_vs_actual_invariant | no |
| F-ARCH-008 | NOT_TESTED | FAILURES ARCH-008 per_sleeve_model_conflicted_with_account_net_exchange | no |
| F-ARCH-011 | NOT_TESTED | FAILURES ARCH-011 restart_depended_on_local_replay | no |
| F-LOGIC-004 | NOT_TESTED | FAILURES LOGIC-004 unsafe_reduce_or_exit_loop | no |
| F-LOGIC-005 | NOT_TESTED | FAILURES LOGIC-005 sub_min_notional_residue_loop | no |
| F-LOGIC-009 | NOT_TESTED | FAILURES LOGIC-009 reconciliation_observes_without_containing_loop | no |
| F-LOGIC-015 | NOT_TESTED | FAILURES LOGIC-015 unclassified_or_ambiguous_state_loop | no |
| F-EXC-001 | NOT_TESTED | FAILURES EXC-001 exchange_snapshot_missing_or_stale | no |
| F-EXC-002 | NOT_TESTED | FAILURES EXC-002 actual_position_unknown | no |
| F-EXC-003 | NOT_TESTED | FAILURES EXC-003 desired_actual_mismatch | no |
| F-EXC-007 | NOT_TESTED | FAILURES EXC-007 reduce_could_flip | no |
| F-EXC-008 | NOT_TESTED | FAILURES EXC-008 sub_min_notional_order | no |
| F-EXC-020 | NOT_TESTED | FAILURES EXC-020 unknown_or_unclassified_event | no |
| F-VERIFY-005 | NOT_TESTED | FAILURES VERIFY-005 no_strong_live_money_test_ladder | no |
| F-TEST-009 | NOT_TESTED | FAILURES TEST-009 tiny_capital_canary | no |
| DONE-04 | NOT_TESTED | Measurable DONE 4 | no |
| TN-F01 | NOT_TESTED | Testnet scenario F1: Stale leader capital / oversizing | no |
| TN-F04 | NOT_TESTED | Testnet scenario F4: Exit sizing | no |
| TN-F12 | FAIL | Testnet scenario F12: Manual reconciliation | no |
| TN-F13 | NOT_TESTED | Testnet scenario F13: Reconciliation tolerance / blind catch-up | no |
| TN-F21 | NOT_TESTED | Testnet scenario F21: Open-safety failure traps REDUCE/CLOSE | no |
| TN-T17 | NOT_TESTED | Testnet transport T17 | no |
| ENG-VAL-01 | NOT_TESTED | No fabricated defaults | no |
| ENG-VAL-03 | NOT_TESTED | Malformed exchange data rejected | no |
| INC-02 | NOT_TESTED | Shared-symbol exposure counted | no |
| INC-09 | NOT_TESTED | Unknown spot/asset meta fails closed | no |
| INC-12 | NOT_TESTED | Minimum notional for every lifecycle | no |
| INC-15 | NOT_TESTED | Close-only with open exposure is visible | no |
| INC-18 | NOT_TESTED | Operator control resolves to the running release | no |
| UI-FP-036 | NOT_TESTED | Live Copy Wallets row: Live PnL unrealized | no |
| UI-FP-044 | NOT_TESTED | Live Copy Wallets row: Exit count | no |
| UI-FP-058 | NOT_TESTED | Wallet expanded detail A: Detail unrealized PnL | no |
| UI-FP-060 | FAIL | Wallet expanded detail A: Detail exposure | no |
| UI-FP-067 | NOT_TESTED | Wallet expanded detail B Open Positions: Open coin | no |
| UI-FP-069 | NOT_TESTED | Wallet expanded detail B Open Positions: Open size | no |
| UI-FP-072 | NOT_TESTED | Wallet expanded detail B Open Positions: Open unrealized PnL | no |
| UI-FP-073 | NOT_TESTED | Wallet expanded detail B Open Positions: Open exposure | no |
| UI-FP-089 | FAIL | Real User Copy Positions / OWNED COPY POSITIONS: Owned signed size | no |
| UI-FP-093 | NOT_TESTED | Real User Copy Positions / OWNED COPY POSITIONS: Owned last copy fill | no |
| UI-FP-094 | NOT_TESTED | Real User Copy Positions / OWNED COPY POSITIONS: Owned last updated | no |
| UI-FP-101 | NOT_TESTED | Real User Copy Positions / ACCOUNT-LEVEL ORPHAN EXCHANGE: Orphan context | no |
| UI-FP-179 | FAIL | WS Health Detail: Last close/error | no |
| UI-FP-185 | FAIL | Controls: Adverse close diff % | no |
| ENG-018 | NOT_TESTED | Leaders trading opposite ways in one coin | no |

## Mapping of covered rows (judged by concept, not by a matrix-owned oracle)
- ORD-002 (reduce_only correctness): covered by CR_RO_01..05 (test_close_rows_behaviour_20261208.py). FAIL on CR_RO_01 and CR_RO_03 (netting sets reduce-only).
- ENG-007 (restart / gap recovery): covered by test_core_missed_fill_10d_no_cursor_20261208.py, now with enabled_at_ms = 12 days back (ruling 10:57Z: fills after enabled_at are missed and replay at any age). FAIL: 10d-1h, 8d, 2d fills not replayed on ad532a1f.
- ENG-015 (sign flip): partly covered by CR_RO_02 (flip with agreeing ledger is not reduce-only). PASS.
- Standing close guard re-send (no matrix ID found): SG-RESEND-01. FAIL.
Not covered here: PRICE-005, PRICE-008, B4-I22, B4-I11, B4-I04, ENG-002, ENG-003, ENG-009, RISK-004/006/014/015, SET-002/008, B4-I01/I02/I25/I26, UI rows (skipped by request).

## Close-specific rows, round 3 (running tests)
- B4-I22 (reduction not trapped by block/allow lists): test_close_rows_b4i22_price005_20261208.py. PASS (EXIT and REDUCE allowed while symbol blocked and illiquid; entry still blocked, control).
- PRICE-005 (reduction never trapped by entry protection): same file. PASS (small reduction allowed under min notional; small entry still blocked, control).
- B4-I11 (owned sleeve survival): test_owned_sleeve_survival_b4i11_20261208.py. PASS (sleeve written by a fill survives a new ManualLedger on the same file).
- PRICE-008 (close adverse diff alert-only, never blocks): NOT RUN. The alert and non-blocking logic is inline in the send function (around line 7553); needs a full send harness. Code reading only.
- ENG-009 (event-lineage persistence): NOT RUN. No lineage implementation found in HL_Live_Copy_Service_Core.py (grep 'lineage' has no hits). Needs a spec from the matrix row before a test can be written.
- RISK-014 (stale/uncertain state containment): NOT RUN. The unreadable-exchange path is covered by close-plan tests, but containment as a row needs a defined oracle.
