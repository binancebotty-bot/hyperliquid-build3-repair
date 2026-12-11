# Graph Report - hyperliquid-build3-repair  (2026-12-11)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 3446 nodes · 9322 edges · 146 communities (117 shown, 29 thin omitted)
- Extraction: 91% EXTRACTED · 9% INFERRED · 0% AMBIGUOUS · INFERRED: 834 edges (avg confidence: 0.88)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `eff73dfa`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- fnum
- utc_now_ms
- HL_Live_Copy_Service_Core.py
- CopyFillMatcher
- sys
- ENGINE_RESIDUAL_harness_2a269ad.py
- DryRunLiveCopyService
- HL_Copy_App_SSOT.py
- pathlib
- tempfile
- HL_Live_Copy_Service.py
- ConfigManager
- subprocess
- re
- run_self_test
- Any
- test_core_ws_pool_and_slots.py
- Path
- UI_harness_fa9d9f55ff.py
- json
- _live_audit_summary_full
- UI_CORRECTION_harness_2d29211.py
- IntentBuilder
- load_ui_state
- self_test
- run_report.py
- ENG-INV-01-02_ENG-010-014_SEM-B1-B4_harness_43731b4f.py
- ENG-INV-01-02_ENG-010-014_SEM-B1-B4_harness_corrected_43731b4f.py
- main
- HEALTH_CORRECTION_harness_fefc2b04.py
- ORDER_CORRECTION_harness_fefc2b04.py
- argparse
- ENG-015-016-TNF17_harness.py
- _load_live_copy_config
- utc_now_iso
- render_home
- ast
- fnum
- threading
- plan_catchup
- ._plan_batch
- main
- tools_memory_profile.py
- ENG-001-004_harness_43731b4f.py
- NLS_RESIDUAL_harness_2a269ad_v4.py
- main
- build_live_integrity_status
- NLS_RESIDUAL_harness_2a269ad_v2.py
- NLS_RESIDUAL_harness_2a269ad_v3.py
- credit_guard.py
- Path
- main
- global_controls_tests
- shutil
- main
- test_core_slot_reservation_pacing.py
- probe_reearn.py
- collections
- Detail
- census_inv_06_09.py
- exchange_truth.py
- main
- time
- main
- _fetch_paged_cached
- Inject
- main
- main
- main
- Master Product Invariants and Certification Contract
- HTMLElement
- test_core_reduce_only_repair.py
- main
- HTMLElement
- UI_FP_FAIL_harness_09e1258003.py
- test_cert_scripts.py
- Architecture Contract — Hyperliquid Build 3 Repair
- sleeve_from_leader_event_position
- test_http_keepalive.py
- test_screen_run4.py
- run
- ENG-INV-06..09 Non-Vacuous Static Census Report
- ENG-015 / ENG-016 / TN-F17 Certification Report
- main
- test_core_sender_key.py
- RISK_harness_fa9d9f55ff.py
- bench_memory_profile.py
- _model_dashboard_response
- TimedLock
- Operating Protocol
- cert_disk_guard.py
- claim_network_stamp
- test_core_standing_close_guard.py
- test_exchange_truth_retry.py
- test_j2_local_rejects.py
- main
- cert_memory_scan.py
- test_core_append_truncate.py
- main
- main
- UI CERT ARTIFACT SCHEMA — required shape for every UI certification card
- _post
- _LatestStatusWriteWorker
- main
- test_core_liq_isolated.py
- test_core_run5_converge.py
- main
- ENG-INV-03-05 CORRECTED Census Report
- ENG-INV-07-09 Runtime Chain Correction
- J4 - PC run scripts for the five certification gaps (main 5e88e89 or later)
- J2 Local Rejects - Proposed Patch Diffs
- main
- test_core_audit_header_cache.py
- types
- test_ui_incremental_summary.py
- Codex wake route — design and scratch proof (FALLBACK, NOT ENABLED)
- card_hygiene.py
- tools/cert — offline halves of the J4 certification gaps (task K2)
- test_core_catchup_collapse.py
- test_core_outage_replay.py
- test_core_warm_dex_clients.py
- Merge instruction — ENG-INV-01..06 rebuild (t_7366969c)
- Build 3 — Product Semantics, Non-Goals and Measurable DONE (Gate 1 freeze)
- Testnet run handover — 2026-10-09
- test_core_cap_size_down.py
- test_g4_fixed_slices.py
- test_single_exchange_order_callsite.py
- Bootstrap
- Certification (Build 3 Repair)
- Certification run status
- Build 3 Repair — Certification Matrix (Boss invariants / controls)
- math
- VirtualClock
- Hyperliquid Build 3 Repair
- AGENTS.md
- ENG-005 through ENG-009 Certification Report
- Multi-Agent Project Workflow
- Mainnet crash and ambiguous-send recovery
- Ledger
- EXHAUSTIVE HYPERLIQUID COPY-TRADING GITHUB REPOSITORY INVENTORY \& AUDIT
- MATRIX_WALK_2026-10-10.md
- DONE10_GATE_d829fce8ff.md
- PRICING_CORRECTION_2d29211148_report.md
- verify_js_reference
- verify_api_endpoint

## God Nodes (most connected - your core abstractions)
1. `fnum()` - 156 edges
2. `SenderGateway` - 111 edges
3. `utc_now_ms()` - 100 edges
4. `LiveCopyCore` - 80 edges
5. `fnum()` - 76 edges
6. `log_error()` - 70 edges
7. `Intent` - 64 edges
8. `self_test()` - 62 edges
9. `canonical_coin_key()` - 62 edges
10. `ConfigManager` - 61 edges

## Surprising Connections (you probably didn't know these)
- `Evidence from building this (2026-10-11, offline, on this host)` --references--> `read_csv_rows()`  [INFERRED]
  tools/cert/README.md → _archive/hl_stage2/HL_Live_Copy_Service_Core.py
- `Row 6 — ledger repair / ownership` --references--> `_has_pending_exit_guard_proof()`  [INFERRED]
  process/PORT_VS_REBUILD.md → _archive/hl_stage2/HL_Live_Copy_Service_Core.py
- `7. Send path: idempotency, cloid` --references--> `DedupeStore`  [INFERRED]
  process/PORT_VS_REBUILD.crosscheck-hermes.md → _archive/hl_stage2/HL_Live_Copy_Service_Core.py
- `6. Open decisions register` --references--> `purge_wallet_everywhere()`  [INFERRED]
  certification/MASTER_PRODUCT_INVARIANTS_AND_CERTIFICATION.md → _archive/hl_stage2/HL_Copy_App_SSOT.py
- `Sources & method` --references--> `_live_audit_summary()`  [INFERRED]
  process/PORT_VS_REBUILD.md → _archive/hl_stage2/HL_Copy_App_SSOT.py

## Import Cycles
- None detected.

## Communities (146 total, 29 thin omitted)

### Community 0 - "fnum"
Cohesion: 0.03
Nodes (26): post_many(), bval(), canonical_coin_key(), classify_operator_action(), classify_reject_category(), classify_send_lifecycle(), classify_terminal_state(), fnum() (+18 more)

### Community 1 - "utc_now_ms"
Cohesion: 0.04
Nodes (32): Results on main 5e88e89 - 15 checks, 5 FAIL (5 findings), CycleSummary, _fill_dir(), _follower_dex_names(), LeaderFill, LeaderFillIngestor, learn_follower_dex(), LiveCopyCore (+24 more)

### Community 2 - "HL_Live_Copy_Service_Core.py"
Cohesion: 0.04
Nodes (55): _append_core_fatal_row(), atomic_write_json(), _attribution_json_safe(), _BoundedRaw, canonical_coin_resolved(), _check(), _coin_key_map(), copy_cursor_ms() (+47 more)

### Community 3 - "CopyFillMatcher"
Cohesion: 0.05
Nodes (40): scan_foreign_ws(), _adoptable_intent_rows(), AuditLogWriter, canonical_copy_fill_id(), claim_copy_fill_process_marker(), CopyAccountIngestor, CopyFillMatcher, ensure_dirs() (+32 more)

### Community 4 - "sys"
Cohesion: 0.04
Nodes (20): check(), finish(), main(), check(), main(), check(), main(), check() (+12 more)

### Community 5 - "ENGINE_RESIDUAL_harness_2a269ad.py"
Cohesion: 0.05
Nodes (30): _check(), compute_convergence_order(), ConvergenceOrder, _expect(), _none(), run_self_test(), CountingRequests, HeadroomMonitor (+22 more)

### Community 6 - "DryRunLiveCopyService"
Cohesion: 0.07
Nodes (11): adverse_diff_pct(), audit_notes_for_fill(), audit_reason_for_fill(), dry_run_intent_audit_decision(), DryRunLiveCopyService, event_authorised_desired_net(), fnum(), LeaderFill (+3 more)

### Community 7 - "HL_Copy_App_SSOT.py"
Cohesion: 0.06
Nodes (54): alignment_status_for_key(), _apply_price_model(), avg(), block(), bps_fee(), build_model_state(), append_expected_fill(), copy_wallet_exposure() (+46 more)

### Community 8 - "pathlib"
Cohesion: 0.05
Nodes (19): block_reasons(), classify(), main(), missing_detail(), _rows(), Audit, Audit, me() (+11 more)

### Community 9 - "tempfile"
Cohesion: 0.08
Nodes (32): check(), check_done10_negative(), check_done10_positive(), check_fexc016_negative(), check_fexc016_positive(), check_fui001_negative(), check_fui001_positive(), check_fui002_negative() (+24 more)

### Community 10 - "HL_Live_Copy_Service.py"
Cohesion: 0.09
Nodes (47): append_send_attempt(), executable_price_from_fill_payload(), fetch_live_fills_range(), fetch_live_fills_since(), fetch_public_executable_quote(), fixed_notional_buffered_cap(), floor_decimal_to_places(), force_fetch_hl_perp_meta() (+39 more)

### Community 11 - "ConfigManager"
Cohesion: 0.06
Nodes (16): ConfigManager, is_valid_wallet(), gw(), make_gateway(), 6. Open decisions register, 8. Source-derived findings for the certification plan, Common preamble (applies to every gap), 2. Switch states OFF / CLOSE ONLY / ON (+8 more)

### Community 12 - "subprocess"
Cohesion: 0.06
Nodes (22): git(), load(), main(), record(), sha(), _sha256(), _sha256(), _sha256() (+14 more)

### Community 13 - "re"
Cohesion: 0.05
Nodes (20): check(), main(), config(), intent(), send(), write_cfg(), sections(), check() (+12 more)

### Community 14 - "run_self_test"
Cohesion: 0.07
Nodes (18): _chain_sorted(), collapse_stale_runs(), close_run(), ManualLedger, normalise_wallet(), run_self_test(), _clean_account_fixture(), ENG-002: Proportional mode end-to-end (+10 more)

### Community 15 - "Any"
Cohesion: 0.08
Nodes (39): active_wallet(), active_wallet_row(), block_num(), _build_execution_quality_rows(), _build_live_top_status(), _build_live_wallet_rows(), core_missing(), core_td() (+31 more)

### Community 16 - "test_core_ws_pool_and_slots.py"
Cohesion: 0.05
Nodes (20): check(), main(), config(), gate(), wallets(), cfg(), check(), main() (+12 more)

### Community 17 - "Path"
Cohesion: 0.06
Nodes (19): acquire_global_instance_lock(), acquire_instance_lock(), append_csv(), audit_history_paths(), DedupeStore, ensure_csv_header(), _global_holder_path(), _global_instance_lock_path() (+11 more)

### Community 18 - "UI_harness_fa9d9f55ff.py"
Cohesion: 0.11
Nodes (25): blocked(), check(), main(), neg_test(), parse_html(), setup_test_env(), test_engine_integrity(), test_inc() (+17 more)

### Community 19 - "json"
Cohesion: 0.07
Nodes (22): Clock, events(), check(), main(), fresh(), write(), check(), main() (+14 more)

### Community 20 - "_live_audit_summary_full"
Cohesion: 0.08
Nodes (35): _account_orphan_signed_size(), _account_reconciliation_baseline_timestamp(), _append_exchange_history(), atomic_write_json(), _build_account_orphan_registry(), _build_account_reconciliation(), _build_execution_quality_summary(), _build_health_summary() (+27 more)

### Community 21 - "UI_CORRECTION_harness_2d29211.py"
Cohesion: 0.12
Nodes (23): blocked(), check(), main(), neg_test(), parse_html(), parse_ssot_home_table_headers(), parse_ssot_table_headers(), setup_test_env() (+15 more)

### Community 22 - "IntentBuilder"
Cohesion: 0.08
Nodes (15): list_perp_dexes(), master_exposure(), IntentBuilder, guarded(), _read(), Conclusion, ENG-001/002/004 Certification Report, ENG-001 Negative Tests (+7 more)

### Community 23 - "load_ui_state"
Cohesion: 0.11
Nodes (31): admin_purge_wallet(), api_equity(), api_get_ui_state(), api_metrics(), api_model_cache_status(), api_norm(), api_set_ui_state(), api_trades() (+23 more)

### Community 24 - "self_test"
Cohesion: 0.07
Nodes (24): append_csv(), atomic_write_json(), classify_ignored_ws_message(), count_csv_data_rows(), ensure_csv_header(), ensure_csv_schema(), ensure_dirs(), extract_ws_fills() (+16 more)

### Community 25 - "run_report.py"
Cohesion: 0.09
Nodes (23): check(), main(), _durable_row(), _fixed_intents(), fresh(), wire_account_net(), build_report(), _f() (+15 more)

### Community 26 - "ENG-INV-01-02_ENG-010-014_SEM-B1-B4_harness_43731b4f.py"
Cohesion: 0.10
Nodes (18): add_check(), add_negative(), ast_parse_file(), count_order_call_sites(), count_process_spawns(), main(), run_negative_mutations(), test_eng010_account_net_truth() (+10 more)

### Community 27 - "ENG-INV-01-02_ENG-010-014_SEM-B1-B4_harness_corrected_43731b4f.py"
Cohesion: 0.10
Nodes (18): add_check(), add_negative(), ast_parse_file(), count_order_call_sites(), count_process_spawns(), main(), run_negative_mutations(), test_eng010_account_net_truth() (+10 more)

### Community 28 - "main"
Cohesion: 0.07
Nodes (11): check(), FakeExchange, main(), error_contexts(), errors(), hold_runtime_state_lock(), wait_for_json_file(), Probe (+3 more)

### Community 29 - "HEALTH_CORRECTION_harness_fefc2b04.py"
Cohesion: 0.11
Nodes (16): check_age_in_write_path_negative(), check_age_in_write_path_positive(), check_age_threshold_negative(), check_age_threshold_positive(), check_freshness_budget_negative(), check_freshness_budget_positive(), check_network_errors_negative(), check_network_errors_positive() (+8 more)

### Community 30 - "ORDER_CORRECTION_harness_fefc2b04.py"
Cohesion: 0.14
Nodes (19): _build_intent(), _cfg(), _check(), FakeExchange, _fresh_ledger(), _git_head(), main(), _make_intent() (+11 more)

### Community 31 - "argparse"
Cohesion: 0.11
Nodes (18): expect_error(), load_module(), main(), record(), run_checks(), run_mailbox_census(), sha256_file(), check_positions() (+10 more)

### Community 32 - "ENG-015-016-TNF17_harness.py"
Cohesion: 0.13
Nodes (16): check(), line_count(), main(), mutate_file(), negative_eng015(), negative_eng016(), negative_tnf17(), positive_eng015() (+8 more)

### Community 33 - "_load_live_copy_config"
Cohesion: 0.14
Nodes (27): _active_live_copy_wallet_count(), add_live_config_wallet(), api_state(), _enforce_live_copy_cap(), _engine_wallet_summary(), _execution_guards_info(), ev(), get_global_controls() (+19 more)

### Community 34 - "utc_now_iso"
Cohesion: 0.17
Nodes (16): build_ws_health_snapshot(), DedicatedLiveWSManager, on_close(), on_error(), on_message(), on_open(), on_ping(), on_pong() (+8 more)

### Community 35 - "render_home"
Cohesion: 0.13
Nodes (23): _account_card_lines(), css_class(), dash_td(), dual(), fmt_dual_or_dash(), fmt_money_or_dash(), fmt_x_or_dash(), format_dd() (+15 more)

### Community 36 - "ast"
Cohesion: 0.16
Nodes (21): get_function_source(), baseline_deps(), closure(), dyn_imports(), git_show(), imports_of(), is_b4(), list_prod() (+13 more)

### Community 37 - "fnum"
Cohesion: 0.13
Nodes (23): _build_live_leader_performance(), _build_live_wallet_derived(), _build_manual_reconciliation_rows(), _build_real_copy_positions(), _classify_owned_exchange_net(), _exchange_field(), _exchange_signed_size(), fnum() (+15 more)

### Community 38 - "threading"
Cohesion: 0.09
Nodes (7): check(), main(), slow_append(), check(), main(), check(), main()

### Community 39 - "plan_catchup"
Cohesion: 0.15
Nodes (17): _g(), _num(), plan_catchup(), _side_of(), _signed(), _start(), acts(), check() (+9 more)

### Community 40 - "._plan_batch"
Cohesion: 0.14
Nodes (15): E2 comparison: net catch-up plan vs the engine's current merge (HL_Live_Copy_Service_Core.py), 0. What was read (evidence base), 1. What the net planner is, 2. Where it would plug in, 3. Invariants the Core imposes on any net planner, 4. Exact risks (with severity), 5. Test evidence (this job's deliverable), 6. GO / NO-GO (+7 more)

### Community 41 - "main"
Cohesion: 0.09
Nodes (6): check(), main(), catch_up(), exit_intent(), fill(), snapshot()

### Community 42 - "tools_memory_profile.py"
Cohesion: 0.15
Nodes (15): _addr(), _avail_mb(), build_intents(), build_matcher_stub(), gen_csv(), _hash(), main(), make_row() (+7 more)

### Community 43 - "ENG-001-004_harness_43731b4f.py"
Cohesion: 0.13
Nodes (10): main(), make_leader_fill(), make_testnet_fetcher(), _mutate_engine_file(), test_eng001_convergence(), test_eng001_negative_test(), test_eng002_negative_test(), test_eng002_proportional_mode() (+2 more)

### Community 44 - "NLS_RESIDUAL_harness_2a269ad_v4.py"
Cohesion: 0.25
Nodes (16): certify_tn_f09(), certify_tn_f10(), certify_tn_f11(), certify_tn_f12(), certify_tn_f18(), certify_tn_f19(), _check(), main() (+8 more)

### Community 45 - "main"
Cohesion: 0.13
Nodes (13): attach_send_result(), clear_unresolved_send(), _mut(), configure_paths(), persist_unresolved_send(), _mut(), _state_write(), check() (+5 more)

### Community 46 - "build_live_integrity_status"
Cohesion: 0.10
Nodes (12): J1 - disk-full robustness: observed behaviour and a proposed patch (main 5e88e89), Proposed patch (engine thread applies it; no Core edit was made here), Two-run control (instrument, not product), audit_write_failure_count(), build_live_integrity_status(), _has_pending_exit_guard_proof(), is_active_row(), is_current_core_row() (+4 more)

### Community 47 - "NLS_RESIDUAL_harness_2a269ad_v2.py"
Cohesion: 0.27
Nodes (15): certify_tn_f09(), certify_tn_f10(), certify_tn_f11(), certify_tn_f12(), certify_tn_f18(), certify_tn_f19(), _check(), main() (+7 more)

### Community 48 - "NLS_RESIDUAL_harness_2a269ad_v3.py"
Cohesion: 0.27
Nodes (15): certify_tn_f09(), certify_tn_f10(), certify_tn_f11(), certify_tn_f12(), certify_tn_f18(), certify_tn_f19(), _check(), main() (+7 more)

### Community 49 - "credit_guard.py"
Cohesion: 0.16
Nodes (15): _check_code_discipline(), _check_command(), _check_edit(), _check_protected(), _check_read(), decide(), _evidence_gap(), _lines() (+7 more)

### Community 50 - "Path"
Cohesion: 0.17
Nodes (18): atomic_write_csv(), _atomic_write_json(), backup_purge_files(), _csv_cache_key(), invalidate_model_cache(), _live_order_intents_path(), load_local_env_file(), _model_dashboard_html_cache_store() (+10 more)

### Community 51 - "main"
Cohesion: 0.12
Nodes (8): check(), _find_projection(), main(), gateway(), leader_fetcher(), mk_intent(), parity_entry(), _probe_leverage()

### Community 52 - "global_controls_tests"
Cohesion: 0.16
Nodes (11): check(), global_controls_tests(), config(), decide(), fill(), send(), set_mid(), last_json() (+3 more)

### Community 53 - "shutil"
Cohesion: 0.31
Nodes (14): certify_tn_f09(), certify_tn_f10(), certify_tn_f11(), certify_tn_f12(), certify_tn_f18(), certify_tn_f19(), _check(), main() (+6 more)

### Community 54 - "main"
Cohesion: 0.11
Nodes (6): check(), main(), _note_read_on_current(), slow(), fetch(), p90()

### Community 55 - "test_core_slot_reservation_pacing.py"
Cohesion: 0.15
Nodes (6): FakeExchange, RecordingSenderGateway, sender_gateway(), SlotReservationPacingTests, place_order(), cancel_order()

### Community 56 - "probe_reearn.py"
Cohesion: 0.21
Nodes (14): builder(), decide(), fill(), r1(), r14(), r14r(), r2(), r3() (+6 more)

### Community 57 - "collections"
Cohesion: 0.17
Nodes (10): as_float(), as_int_ms(), audit_files(), emit(), load_json(), classify(), decide(), index_audit() (+2 more)

### Community 58 - "Detail"
Cohesion: 0.10
Nodes (19): Addendum - independent re-run by `hermes:implementation-owner` (deepseek-flash), Corrections, Detail, `hermes/e1` (`84223ce0b0`) -> MERGE (flaky baseline test appeared), `hermes/e2` (`4128499ac4`) -> MERGE, `hermes/f1` (`55430af3ec`) -> RESOLVE first, `hermes/f2` (`0152bcdedc`) -> RESOLVE first, `hermes/j1-diskfull` (`537088cffb`) -> RESOLVE first (+11 more)

### Community 59 - "census_inv_06_09.py"
Cohesion: 0.23
Nodes (9): all_py_files(), check_inv06(), check_inv07(), check_inv08(), check_inv09(), file_lines(), main(), run_mutation_tests() (+1 more)

### Community 60 - "exchange_truth.py"
Cohesion: 0.14
Nodes (9): env_with_file(), identity_ok(), master_account_net(), _match(), resolve_settlement(), runtime_master_identity(), _state_payloads(), terminal_reject_evidence() (+1 more)

### Community 61 - "main"
Cohesion: 0.13
Nodes (6): check(), main(), engine_order(), land(), load_run(), producer()

### Community 62 - "time"
Cohesion: 0.17
Nodes (6): slow(), fetch(), main(), markers(), main(), one()

### Community 63 - "main"
Cohesion: 0.15
Nodes (8): check(), main(), config(), fill(), gateway(), order(), send(), set_mids()

### Community 64 - "_fetch_paged_cached"
Cohesion: 0.18
Nodes (13): _fetch_paged_cached(), _fetch_user_fills_by_time(), _fetch_user_fills_cached(), _fetch_user_fills_paged(), _fetch_user_funding_cached(), _fetch_user_funding_paged(), _fill_dedupe_key(), _funding_dedupe_key() (+5 more)

### Community 66 - "main"
Cohesion: 0.12
Nodes (5): check(), main(), _note_read_on_current(), slow(), fetch()

### Community 67 - "main"
Cohesion: 0.13
Nodes (6): check(), main(), _note_read_on_current(), slow(), fetch(), p90()

### Community 68 - "main"
Cohesion: 0.12
Nodes (4): check(), main(), __init__(), order()

### Community 69 - "Master Product Invariants and Certification Contract"
Cohesion: 0.12
Nodes (16): 10. Rulings after v0.4, 1. Purpose, 2. Provenance, 3.1 Record fields (matrix schema `hl_certification_matrix_v1`), 3.2 Evidence rules ("everything proven, nothing assumed"), 3.3 What "certified for mainnet" means, 3. How to use this contract, 4.1 Precedence (highest first) (+8 more)

### Community 70 - "HTMLElement"
Cohesion: 0.12
Nodes (3): HTMLElement, SimpleHTMLParser, verify_html_element()

### Community 71 - "test_core_reduce_only_repair.py"
Cohesion: 0.14
Nodes (5): poll_copy_account_fills(), Audit, Ledger, run(), rows()

### Community 72 - "main"
Cohesion: 0.15
Nodes (6): check(), main(), _note_read_on_current(), slow(), fetch(), p90()

### Community 73 - "HTMLElement"
Cohesion: 0.13
Nodes (3): extract_table_headers(), HTMLElement, SimpleHTMLParser

### Community 74 - "UI_FP_FAIL_harness_09e1258003.py"
Cohesion: 0.23
Nodes (8): build_payloads(), check(), flat(), main(), mutate_and_render(), neg(), raw_state(), run_dom()

### Community 75 - "test_cert_scripts.py"
Cohesion: 0.16
Nodes (4): ExportLeaderFills, Gap2MemoryScan, Gap5DiskGuard, load_module()

### Community 76 - "Architecture Contract — Hyperliquid Build 3 Repair"
Cohesion: 0.13
Nodes (14): Architect's job, Architecture Contract — Hyperliquid Build 3 Repair, Automatic Architect escalation, Build 4 requirements source set, Chosen repair, Completion definition, Conflict rule, Full project acceptance scope (+6 more)

### Community 77 - "sleeve_from_leader_event_position"
Cohesion: 0.14
Nodes (9): Answer, Consequences, G4-C2A — READ-ONLY MARK SOURCE INVENTORY (Architect F3), Precise blocker for Architect ruling, Question, Trace table, FixedModeAuthorityConflict, proportional_sleeve_scale() (+1 more)

### Community 78 - "test_http_keepalive.py"
Cohesion: 0.13
Nodes (3): _Flaky, H, Mon

### Community 79 - "test_screen_run4.py"
Cohesion: 0.17
Nodes (5): check(), fake_urlopen(), FakeResp, main(), write_csv()

### Community 80 - "run"
Cohesion: 0.23
Nodes (3): Gap1OutageClassifier, Gap3LiqParity, run()

### Community 81 - "ENG-INV-06..09 Non-Vacuous Static Census Report"
Cohesion: 0.15
Nodes (9): _fill_key(), master_userfills(), master_userfills_all_dexes(), ENG-INV-06..09 Non-Vacuous Static Census Report, ENG-INV-06: No new engine/runtime around Build 3, ENG-INV-09: Exchange truth outranks local replay, File Hashes, Mutation Test Summary (+1 more)

### Community 82 - "ENG-015 / ENG-016 / TN-F17 Certification Report"
Cohesion: 0.15
Nodes (11): reconcile_sleeve(), Conclusion, ENG-015 / ENG-016 / TN-F17 Certification Report, ENG-015: Sign flip handling, ENG-016: Build 4 leftovers on the shared follower account, File Hashes (Tested Commit), Harness, Mutations Applied (Negative Tests) (+3 more)

### Community 84 - "test_core_sender_key.py"
Cohesion: 0.18
Nodes (3): check(), main(), wait_for_json_file()

### Community 85 - "RISK_harness_fa9d9f55ff.py"
Cohesion: 0.22
Nodes (7): check(), main(), neg_test(), run_engine_checks(), config(), decide(), fill()

### Community 86 - "bench_memory_profile.py"
Cohesion: 0.21
Nodes (4): main(), make_csv(), measure(), rss_mb()

### Community 87 - "_model_dashboard_response"
Cohesion: 0.20
Nodes (9): _kick_model_cache_refresh_background(), _refresh(), _model_cache_snapshot_nonblocking(), model_dashboard(), _model_dashboard_html_cache_get(), _model_dashboard_html_cache_latest_get(), _model_dashboard_last_good_html_disk_get(), _model_dashboard_response() (+1 more)

### Community 89 - "Operating Protocol"
Cohesion: 0.17
Nodes (11): Architect, Architectural interrupt, Control model, Controller, Evidence discipline, GitHub discipline, Hermes, Hermes reporting convention — Richard instruction, October 2026 (+3 more)

### Community 90 - "cert_disk_guard.py"
Cohesion: 0.30
Nodes (9): load_rows(), decide(), deny_write(), icacls_available(), main(), rows(), restore_write(), _run() (+1 more)

### Community 91 - "claim_network_stamp"
Cohesion: 0.20
Nodes (6): claim_network_stamp(), network_endpoints(), NetworkConfigError, resolve_networks(), stamp_state_refusal(), state_present()

### Community 92 - "test_core_standing_close_guard.py"
Cohesion: 0.24
Nodes (4): Audit, guard(), Ledger, plan()

### Community 93 - "test_exchange_truth_retry.py"
Cohesion: 0.22
Nodes (4): ReadTimeout, Resp, run(), slow()

### Community 95 - "main"
Cohesion: 0.22
Nodes (4): check(), main(), fill(), send()

### Community 96 - "cert_memory_scan.py"
Cohesion: 0.25
Nodes (5): core_import(), decide(), main(), measure(), rss_mb()

### Community 98 - "main"
Cohesion: 0.27
Nodes (5): check(), main(), authority_for(), fresh(), wire_account_net()

### Community 99 - "main"
Cohesion: 0.22
Nodes (3): check(), main(), run()

### Community 100 - "UI CERT ARTIFACT SCHEMA — required shape for every UI certification card"
Cohesion: 0.20
Nodes (9): A tool failure is not a product gap, Control-write rows: the authorised isolated write-test (controller ruling), Environment (verified — get this wrong and the probe fails while the product is fine), Hard requirements (each has already caused a FAIL), Required artifact shape, THE PROCESS RULE — bind to the build the RUNNING PROCESS loads, not the disk HEAD, The rule that governs all of it, The two review rules (controller-confirmed additions) (+1 more)

### Community 101 - "_post"
Cohesion: 0.22
Nodes (5): http_post(), _post(), rolling_day_pnl(), start_keepalive(), loop()

### Community 104 - "test_core_liq_isolated.py"
Cohesion: 0.22
Nodes (3): Fake, leader(), post()

### Community 107 - "ENG-INV-03-05 CORRECTED Census Report"
Cohesion: 0.22
Nodes (8): Artifacts, ENG-INV-03-05 CORRECTED Census Report, Internal Imports (correctly classified as INTERNAL, not third-party), Invariants Checked, Method, Non-Vacuous Negative Test, Summary, Target Files

### Community 108 - "ENG-INV-07-09 Runtime Chain Correction"
Cohesion: 0.22
Nodes (8): Correction Summary, ENG-INV-07-09 Runtime Chain Correction, Engine Self-Test (Supporting Evidence — DRY RUN), Invariant Results, Negative Tests (Dry-Run), Real Testnet Order/Fill (NOT_ESTABLISHED), Rules Followed, What Was Done

### Community 109 - "J4 - PC run scripts for the five certification gaps (main 5e88e89 or later)"
Cohesion: 0.22
Nodes (8): 0. Common preamble (every gap), 1. Outage recovery (gap 1), 2. Memory flat on new main (gap 2), 3. Liquidation parity vs exchange liquidationPx (gap 3), 4. Realistic-load latency, Phase R (gap 4), 5. Disk-full robustness (gap 5), 6. Batch plan (one PC session), J4 - PC run scripts for the five certification gaps (main 5e88e89 or later)

### Community 110 - "J2 Local Rejects - Proposed Patch Diffs"
Cohesion: 0.25
Nodes (7): Implementation Notes, J2 Local Rejects - Proposed Patch Diffs, Patch 1: Enhance Resting-Order Churn Check, Patch 2: Local Reject for Price Outside 0.2% Band, Patch 3: Add Terminal State Classification for New Reject, Patch 4: Add Operator Action for New Reject, Test Results Summary

### Community 114 - "test_ui_incremental_summary.py"
Cohesion: 0.43
Nodes (4): check(), main(), _payload_check(), row()

### Community 115 - "Codex wake route — design and scratch proof (FALLBACK, NOT ENABLED)"
Cohesion: 0.25
Nodes (7): Codex wake route — design and scratch proof (FALLBACK, NOT ENABLED), Design, Measured (scratch target only), Residual risks — why it is not enabled, Scratch artefacts, The activation line (deliberately NOT applied), What Codex is on this host

### Community 116 - "card_hygiene.py"
Cohesion: 0.36
Nodes (3): main(), pick_lane(), main()

### Community 117 - "tools/cert — offline halves of the J4 certification gaps (task K2)"
Cohesion: 0.25
Nodes (7): Evidence from building this (2026-10-11, offline, on this host), Input layouts, Model split, Safety (all scripts), Scripts, tools/cert — offline halves of the J4 certification gaps (task K2), Which J4 gaps still need the live engine

### Community 121 - "Merge instruction — ENG-INV-01..06 rebuild (t_7366969c)"
Cohesion: 0.29
Nodes (6): Branch and base, Changed files vs origin/main, Merge instruction — ENG-INV-01..06 rebuild (t_7366969c), Register accounting (832-row origin/main base), Schema preservation, Suggested review checks (do not merge without approval)

### Community 122 - "Build 3 — Product Semantics, Non-Goals and Measurable DONE (Gate 1 freeze)"
Cohesion: 0.29
Nodes (6): 1. Preserved product behaviour (must survive the repair), 2. Trading-authority model (the frozen semantics), 3. Explicit non-goals, 4. Measurable downstream DONE (project completion), 5. Open items this freeze does NOT resolve (carried forward, not silently merged), Build 3 — Product Semantics, Non-Goals and Measurable DONE (Gate 1 freeze)

### Community 123 - "Testnet run handover — 2026-10-09"
Cohesion: 0.29
Nodes (6): 1. What was merged to `main` (human authority: Boss / Richard, "Merge" decision 2026-10-09T14:04Z), 2. Testnet run status: IN PROGRESS, no trade placed yet, 3. Build 4 and the mainnet leftovers — must be handled before ANY mainnet launch, 4. Things the Controller/Architect should reconcile, 5. What's left next, Testnet run handover — 2026-10-09

### Community 127 - "Bootstrap"
Cohesion: 0.33
Nodes (5): Architect bootstrap, Bootstrap, Controller bootstrap, Current first gate: BUILD3_SOURCE_BASELINE_IMPORT_1, Hermes bootstrap

### Community 128 - "Certification (Build 3 Repair)"
Cohesion: 0.33
Nodes (5): Certification (Build 3 Repair), Read order for an agent starting here, Recording a run, Regenerating the matrix, Rules

### Community 129 - "Certification run status"
Cohesion: 0.33
Nodes (5): By area, Certification run status, Requirements that need mainnet proof, Requirements with a recorded result, Runs

### Community 130 - "Build 3 Repair — Certification Matrix (Boss invariants / controls)"
Cohesion: 0.33
Nodes (5): Build 3 Repair — Certification Matrix (Boss invariants / controls), Matrix, Models used (per part), Reproduce, Test-suite health (how "mock-proven" was established)

### Community 133 - "Hyperliquid Build 3 Repair"
Cohesion: 0.40
Nodes (4): Hyperliquid Build 3 Repair, Immediate state, Read order, Roles

### Community 135 - "ENG-005 through ENG-009 Certification Report"
Cohesion: 0.50
Nodes (3): Checks, ENG-005 through ENG-009 Certification Report, Non-Vacuous Negative Tests

### Community 136 - "Multi-Agent Project Workflow"
Cohesion: 0.50
Nodes (3): Communication to Claude, Multi-Agent Project Workflow, Pre-authorisation (operator, binding on every agent)

### Community 137 - "Mainnet crash and ambiguous-send recovery"
Cohesion: 0.50
Nodes (3): After a crash or uncertain send, Mainnet crash and ambiguous-send recovery, Wallet-roster changes

## Knowledge Gaps
- **29 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `main()` connect `main` to `time`, `tempfile`, `math`, `threading`?**
  _High betweenness centrality (0.033) - this node is a cross-community bridge._
- **Should `fnum` be split into smaller, more focused modules?**
  _Cohesion score 0.030477809483334346 - nodes in this community are weakly interconnected._
- **Why does `fnum()` connect `fnum` to `utc_now_ms`, `HL_Live_Copy_Service_Core.py`, `CopyFillMatcher`, `._plan_batch`, `ConfigManager`, `build_live_integrity_status`, `run_self_test`, `Path`, `IntentBuilder`?**
  _High betweenness centrality (0.031) - this node is a cross-community bridge._
- **Should `utc_now_ms` be split into smaller, more focused modules?**
  _Cohesion score 0.03617899079657252 - nodes in this community are weakly interconnected._
- **Why does `SenderGateway` connect `fnum` to `HL_Live_Copy_Service_Core.py`, `CopyFillMatcher`, `ConfigManager`, `run_self_test`, `Path`, `ENG-INV-01-02_ENG-010-014_SEM-B1-B4_harness_43731b4f.py`, `ENG-INV-01-02_ENG-010-014_SEM-B1-B4_harness_corrected_43731b4f.py`, `ORDER_CORRECTION_harness_fefc2b04.py`?**
  _High betweenness centrality (0.031) - this node is a cross-community bridge._
- **Should `HL_Live_Copy_Service_Core.py` be split into smaller, more focused modules?**
  _Cohesion score 0.03903286978508218 - nodes in this community are weakly interconnected._
- **Should `CopyFillMatcher` be split into smaller, more focused modules?**
  _Cohesion score 0.04692982456140351 - nodes in this community are weakly interconnected._