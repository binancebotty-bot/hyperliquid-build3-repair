# M-RISK test report

Pinned worktree HEAD: `717de075cf5e6d2b4f5e95f0e60a23bf33501feb`.
Environment: Python `C:/Users/wigmore/.hermes/hermes-agent/venv/Scripts/python.exe`; `TMPDIR`, `TEMP`, `TMP`, `HL_LIVE_AUDIT_DIR` under `C:/Users/wigmore/.hermes/cache/scratch/matrix-out/risk/`; `HL_LIVE_ENV_FILE=C:/Users/wigmore/.hermes/cache/scratch/matrix-out/risk/absent.env` (absent); leader/follower=testnet; `HL_LIVE_WS_ENABLED=0`; `HL_LIVE_ALLOW_WINDOWS=0`; `HL_ENABLE_LIVE_SEND=0`.

The new test file ran unpiped with exit code 1 (2 failed, 2 passed, 2 skipped). RISK-009 and RISK-010 tests are red at the real ownership gate (`OWNERSHIP_GATE_MISSING_EXCHANGE_PROOF`) before their targeted wallet controls are reached; this is recorded as a finding/blocker, not weakened. Existing `test_send_switch_rows_20261208.py` ran unpiped: exit 1, 32 tests (1 unrelated `ORD-002` failure, 2 skipped); its RISK rows listed below passed. `test_ownership_rows_20261208.py`: exit 0, 3 passed. `test_close_missing_follower_mid.py`: exit 0, 4/4 checks passed.

| Row ID | Test | Status | One line |
|---|---|---|---|
| RISK-001 | `test_send_switch_rows_20261208.py::ControlRowsTests.test_RISK001_003_caps_parse_and_fresh_read` | ALREADY COVERED | Run result: PASS (in 32-test run; suite exit 1 on ORD-002). |
| RISK-002 | `test_send_switch_rows_20261208.py::ControlRowsTests.test_RISK001_003_caps_parse_and_fresh_read` | ALREADY COVERED | Run result: PASS (in 32-test run; suite exit 1 on ORD-002). |
| RISK-003 | `test_send_switch_rows_20261208.py::ControlRowsTests.test_RISK001_003_caps_parse_and_fresh_read` | ALREADY COVERED | Run result: PASS (in 32-test run; suite exit 1 on ORD-002). |
| RISK-004 | `test_send_switch_rows_20261208.py::FreshMidAndRiskTests.test_RISK004_max_order_notional_blocks_open_not_close` | ALREADY COVERED | Run result: PASS (in 32-test run; suite exit 1 on ORD-002). |
| RISK-005 | `test_send_switch_rows_20261208.py::ControlRowsTests.test_RISK005_marketable_bps_read` | ALREADY COVERED | Run result: PASS (in 32-test run; suite exit 1 on ORD-002). |
| RISK-007 | `test_send_switch_rows_20261208.py::ControlRowsTests.test_RISK007_allowlist` | ALREADY COVERED | Run result: PASS (in 32-test run; suite exit 1 on ORD-002). |
| RISK-008 | `test_send_switch_rows_20261208.py::ControlRowsTests.test_RISK008_blocklist_blocks_entry_not_exit` | ALREADY COVERED | Run result: PASS (in 32-test run; suite exit 1 on ORD-002). |
| RISK-009 | `test_matrix_risk.py::test_RISK009_daily_loss_limit_must_block_breached_wallet_entry` | FAIL | Refusal was `OWNERSHIP_GATE_MISSING_EXCHANGE_PROOF`; the daily-loss assertion was not reached. |
| RISK-010 | `test_matrix_risk.py::test_RISK010_max_diff_pct_must_bound_wallet_entry_price` | FAIL | Refusal was `OWNERSHIP_GATE_MISSING_EXCHANGE_PROOF`; the max-diff assertion was not reached. |
| RISK-012 | `test_matrix_risk.py::test_RISK012_global_off_safe_stop_blocks_every_wallet_before_send` | PASS | `send_if_allowed` returned `MASTER_REAL_ORDERS_OFF`; no `_send_real` or placement call. |
| RISK-013 | `test_matrix_risk.py::test_RISK013_testnet_mode_boundary_cannot_be_proved_without_runtime_configuration` | SKIPPED (requires running engine/network identity census) | An in-process sender test cannot establish that running accounts/networks are isolated. |
| RISK-014 | `test_matrix_risk.py::test_RISK014_unknown_wallet_mode_fails_closed_before_send` | PASS | Unknown wallet mode was refused by `send_if_allowed` before send. |
| RISK-016 | `test_matrix_risk.py::test_RISK016_manual_order_cap_cannot_be_driven_through_copy_sender` | SKIPPED (manual-order UI/process route) | Manual sends are outside the copy-sender entry point; existing legacy-only test also skipped. |

No engine source was edited. No commit or push was made.