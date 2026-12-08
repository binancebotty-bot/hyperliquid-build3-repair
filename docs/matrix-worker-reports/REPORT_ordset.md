# ORD/SET matrix results

Target HEAD: `717de075cf5e6d2b4f5e95f0e60a23bf33501feb`

| Row ID | test | result | one line |
|---|---|---|---|
| ORD-003 | `test_send_switch_rows_20261208.py::ControlRowsTests.test_ORD003_below_min_notional_entry_not_sent` | ALREADY COVERED | PASS, 1 test; below-minimum intent decision rejected. |
| ORD-004 | `test_send_switch_rows_20261208.py::ControlRowsTests.test_ORD004_size_floor_and_zero` | ALREADY COVERED | PASS, 1 test; rounding-down and zero-size assertions passed. |
| ORD-005 | `test_matrix_ordset.py::OrdSetExternalCensus.test_ORD_005_exactly_once_identity` | SKIPPED | Requires exchange-owned ambiguous-submit outcome and truth reconciliation. |
| ORD-007 | `test_send_switch_rows_20261208.py::ControlRowsTests.test_ORD007_per_run_send_limit_present` | ALREADY COVERED | SKIPPED by fixture: prior OD-16 rationale says legacy-only/open; no verified behavior exercised. |
| ORD-009 | `test_matrix_ordset.py::OrdSetExternalCensus.test_ORD_009_signing_key_valid_on_follower_network` | SKIPPED | Requires follower-network userRole/key-authority census plus alert/diff sinks. |
| SET-001 | `test_matrix_ordset.py::OrdSetExternalCensus.test_SET_001_ack_is_not_settlement` | SKIPPED | Requires independent MASTER fills and position truth. |
| SET-002 | `test_matrix_ordset.py::OrdSetExternalCensus.test_SET_002_master_settlement_all_dex_scopes` | SKIPPED | Requires all live perp DEX scopes and scoped userFillsByTime responses. |
| SET-003 | `test_matrix_ordset.py::OrdSetExternalCensus.test_SET_003_terminal_reject_clears_safely` | SKIPPED | Requires exchange-derived rejection and authoritative all-scope no-fill evidence. |
| SET-004 | `test_matrix_ordset.py::OrdSetExternalCensus.test_SET_004_partial_fill` | SKIPPED | Requires exchange-confirmed partial fill and resulting position evidence. |
| SET-005 | `test_matrix_ordset.py::OrdSetExternalCensus.test_SET_005_crash_before_oid` | SKIPPED | Requires real sender termination between submit and oid persistence plus successor reconciliation. |
| SET-006 | `test_matrix_ordset.py::OrdSetExternalCensus.test_SET_006_reconciliation_gate_before_authority` | SKIPPED | Requires independent MASTER baseline, owned-fill, unresolved-reservation and position census. |
| SET-007 | `test_matrix_ordset.py::OrdSetExternalCensus.test_SET_007_testnet_entry_certification` | SKIPPED | Requires genuine post-start testnet leader event and testnet fill/capital evidence. |
| SET-008 | `test_matrix_ordset.py::OrdSetExternalCensus.test_SET_008_testnet_exit_certification` | SKIPPED | Requires genuine testnet reduction, attributed exit fill and reconciliation evidence. |
| ORD-010 | `test_matrix_ordset.py::OrdSetExternalCensus.test_ORD_010_stale_entry_missed_entry_path` | SKIPPED | Requires captured leader timestamps and exercising sender-delay/missed-entry behavior. |
| SET-009 | `test_matrix_ordset.py::OrdSetExternalCensus.test_SET_009_ledger_matches_exchange` | SKIPPED | Requires independent follower-fill feed and ledger-versus-exchange coin census. |

## Execution

- Existing test selectors ran with the required venv/env isolation: exit code 0; 2 passed, 1 skipped (ORD-007).
- New copied test file ran directly with the required venv/env isolation: exit code 0; 12 skipped, 0 executed assertions.
- `HL_LIVE_ENV_FILE` was set to empty; testnet networks selected; WS disabled; no live send enabled; audit/temp paths under scratch.
- No engine source modified; no commit or push.
