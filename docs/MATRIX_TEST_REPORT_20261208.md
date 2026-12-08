# Matrix test report — 2026-12-08

Baseline: tests branch on `717de075cf5e6d2b4f5e95f0e60a23bf33501feb` (Graphify basis is stale per task; source searched directly). Newest-head ORD-002 PASS is separate and is not part of this baseline.

## Covered rows

| Row ID | Test | PASS/FAIL | Reason |
|---|---|---|---|
| B4-I22 | `_archive/hl_stage2/test_matrix_price.py::test_close_sends_with_both_follower_mids_missing` | PASS | Entry-price quote unavailability does not trap a close; the close is sent at the leader fill reference. |

The inherited test helper stubs `_pre_exchange_asset_safety` and `_pre_send_ownership_gate`; consequently this test is NOT evidence for ownership or asset-safety rows. One selected row only; the requested 10-row minimum was not achieved.

## Skipped rows

All filtered NOT_TESTED rows not listed as covered below are skipped. Most require live exchange settlement/fill identity, running engine/process census, UI/runtime control acknowledgement, multi-DEX truth or durable restart/recovery; a unit-level final-order fake cannot establish those. Rows requiring authentic ownership and asset-safety proof are also skipped because the model helper bypasses those gates.

## Full filtered source list (id | feature | expected_behaviour)

- ENG-INV-01 | Build 3 invariant 1 | One process.
- ENG-INV-10 | Build 3 invariant 10 | API acknowledgement is not settlement; physical sends require independent MASTER fill/position verification.
- ENG-INV-12 | Build 3 invariant 12 | Convergence orders move actual toward desired and never blindly flatten unrelated pre-existing inventory.
- ENG-SEM-B1 | Trading authority B1 | Frozen baseline plus genuine post-baseline leader events are the ONLY trading authority; desired exposure derives from that lineage.
- ENG-SEM-B2 | Trading authority B2 | Current leader position / restart / snapshot create ZERO new trade authority; a snapshot never mints a desired target or order.
- ENG-SEM-B3 | Trading authority B3 | Follower exchange state is authoritative for ACTUAL exposure and settlement measurement.
- ENG-SEM-B4 | Trading authority B4 | Snapshot vs lineage divergence is surfaced for adjudication, never converted into a trading decision.
- ENG-003 | Fixed mode end-to-end | Fixed mode executes using recovered intended semantics, never fixed-notional-per-fill. Until ruled, fixed mode is HOLD fail-closed with ZERO orders and surfaces FIXED_MODE_AUTHORITY_HOLD.
- ENG-005 | Multi-wallet aggregation (account-net) | Several leaders on the same coin net to ONE account-level desired per coin; opposing leaders produce one net order (TEST-006).
- ENG-006 | Multi-DEX / HIP-3 truth | Leader and follower snapshots include every perp DEX scope; a HIP-3 position is seen and reconciled.
- ENG-007 | Restart / gap recovery | Kill/restart before send, after send, after partial fill, after full fill, after reject, after cancel: recovers from exchange truth, no local-position replay, zero new authority (TEST-003).
- ENG-008 | Pre-existing unrelated inventory preserved | Exposure present at baseline that is not engine-owned is never altered by convergence (UNATTRIBUTED_BASELINE).
- ENG-009 | Event-lineage persistence rules | Lineage persists only in SERVICE_STATE_FILE coupled to processed-event identity; missing/corrupt/stale -> fail closed ZERO authority until deterministic replay.
- ENG-010 | Account-net truth only | Actual-net is MASTER account-net; wallet-local simulated state is never truth; unavailable -> ACCOUNT_NET_TRUTH_UNAVAILABLE with zero authority.
- ENG-011 | In-flight suppression | Unsettled sends block overlapping/duplicate authorisation; durable reservation survives stale self.state persist (DURABLE_IN_FLIGHT_STATE_CLOBBER regression).
- ENG-012 | Low-latency copy | Leader event to order-on-wire latency measured and within an agreed bound on testnet; WS path primary, poll as repair.
- ENG-013 | Deterministic audit trail | Every order is traceable leader event -> target -> order -> settlement with ids and timestamps in order_intents/send_attempts.
- ENG-014 | Dropped/duplicated/reordered events | Final exchange position converges after WS loss, duplication and reordering (TEST-004).
- ENG-015 | Sign flip handling | Leader flip: reduce-only flatten leg first, open leg only after exchange-confirmed flat, never flipping unrelated inventory.
- ENG-016 | Build 4 leftovers on the shared follower account | Open orders and positions left on the shared follower account by Build 4 (and by earlier Build 3 runs) are pre-existing unrelated inventory: the engine never adopts, sizes against, amends, cancels, flattens or counts them as owned, and the UI shows them as unowned. Any cleanup is a separate operator decision.
- PRICE-001 | Authoritative mark for OPEN/INCREASE/FLIP | One ruled mark source with a proven age bound is used on every OPEN/INCREASE/FLIP path. Currently BLOCKED: no validated-freshness mark reaches apply_fixed_sleeve_event(); fill.price is used with no age check.
- PRICE-002 | Public quote freshness | Cached public executable quote is used only within HL_LIVE_QUOTE_CACHE_TTL_MS (default 1000 ms); older -> refetch; unusable -> EXECUTABLE_QUOTE_UNAVAILABLE.
- PRICE-003 | Entry price bound | ENTRY/INCREASE never executes worse than the approved bound versus the causative leader reference; the exchange order itself enforces the bound (limit/IOC).
- PRICE-004 | PRICE_WAIT | Unacceptable entry price -> no order, event target preserved; later valid price executes exactly once.
- PRICE-006 | Adverse-diff measure is meaningful | adverse_diff_pct is computed against an independent executable price, not against the fill price itself (structural zero).
- PRICE-008 | Close adverse diff | Close adverse diff limit (HL_LIVE_MAX_CLOSE_ADVERSE_DIFF_PCT default 0.25; UI 'Adverse close diff %') applied as configured and cannot trap an exit unless explicitly intended.
- ORD-003 | Minimum notional | Orders below the exchange/configured minimum are not sent and do not create target authority or silent residue.
- ORD-004 | Size rounding | Size quantised to asset szDecimals from the SAME network's meta; zero after rounding -> no order.
- ORD-005 | Exactly-once execution identity | One canonical logical event identity and one deterministic execution identity; ambiguous submission stays UNRESOLVED (no resubmit) until exchange truth resolves it.
- ORD-007 | Per-run send limit | HL_LIVE_AUTO_SEND_MAX_PER_RUN (default 1) and HL_LIVE_AUTO_SEND_WALLET restriction behave as configured and are visible to the operator.
- ORD-009 | Signing key valid on follower network | Before any order, the engine confirms via userRole on the follower network that its signing key is the follower account or an agent that account approved, and refuses to start otherwise. A definite exchange rejection of the signer ('User or API Wallet ... does not exist') is terminal (SENDER_KEY_NOT_VALID_ON_FOLLOWER_NETWORK), never ORDER_UNKNOWN: it stops all sending until restart, shows a red engine alert, and records a Critical diff for each trade it could not send. Key values are never printed or logged.
- SET-001 | ACK is not settlement | In-flight remains blocking after API ACK until independent MASTER userFills plus resulting position prove fill, or terminal rejection proves no fill.
- SET-002 | Settlement on MASTER across all DEX scopes | userFillsByTime queried per perp DEX scope with dex param; deterministic dedupe; missing scope fails closed.
- SET-003 | Terminal reject clears safely | Clear requires exchange-derived terminal rejection plus post-attempt MASTER no-fill across all scopes; caller boolean alone forbidden.
- SET-004 | Partial fill | Ownership advances only by confirmed fill; residual authorised delta remains; no duplicate quantity (TEST-005).
- SET-005 | Crash before oid | Crash between send and oid persistence reconciles from started_ms + intent attributes and stays blocking if ambiguous.
- SET-006 | Reconciliation gate before authority | MASTER net = unattributed baseline + confirmed engine-owned actual +/- unresolved reserved, within tolerance, before any convergence order.
- SET-007 | Testnet entry certification | All REAL_TESTNET_ENTRY sub-gates: genuine post-start leader OPEN/INCREASE observed, fill identity verified, fresh leader capital, copy scale correct, expected qty == actual testnet fill, ownership established, reconciliation clean, single physical submission.
- SET-008 | Testnet exit certification | All REAL_TESTNET_EXIT sub-gates: genuine reduction/close observed, reduction fraction correct, attributed qty used, exit fill matches, no capital resizing of exit, ownership updated, reconciliation clean.
- RISK-001 | Global control: Max total live exposure ($) | gcMaxTotal -> global_controls.max_total_live_exposure_usd; 0/blank = disabled. Saved value must be enforced by the running engine without restart (Boss 2026-10-09: the controls must function; values may be retuned).
- RISK-002 | Global control: Max per-asset directional exposure ($) | gcMaxDir -> max_asset_directional_exposure_usd. Saved value must be enforced by the running engine without restart (Boss 2026-10-09: the controls must function; values may be retuned).
- RISK-003 | Global control: Max per-wallet exposure ($) | gcMaxWallet -> max_wallet_exposure_usd. Saved value must be enforced by the running engine without restart (Boss 2026-10-09: the controls must function; values may be retuned).
- RISK-004 | Global control: Max per-order notional ($) | gcMaxOrder -> max_order_notional_usd; blocks NEW ENTRY above cap with BLOCKED_GLOBAL_MAX_ORDER_NOTIONAL; never blocks reduce/close. Saved value must be enforced by the running engine without restart (Boss 2026-10-09: the controls must function; values may be retuned).
- RISK-005 | Global control: Marketable slippage % | gcMktPct -> marketable_bps (UI shows %, stored converted). Saved value must be enforced by the running engine without restart (Boss 2026-10-09: the controls must function; values may be retuned).
- RISK-007 | Global control: Symbol allowlist | gcAllowlist -> symbol_allowlist; empty = all allowed. Saved value must be enforced by the running engine without restart (Boss 2026-10-09: the controls must function; values may be retuned).
- RISK-008 | Global control: Symbol blocklist | gcBlocklist -> symbol_blocklist. Saved value must be enforced by the running engine without restart (Boss 2026-10-09: the controls must function; values may be retuned).
- RISK-009 | Per-wallet daily loss limit | daily_loss_limit stops new entries for that wallet when breached, or is labelled display-only. Source census: stored and logged only; no enforcement found.
- RISK-010 | Per-wallet max diff % | max_diff_pct applied as the entry price bound for that wallet.
- RISK-012 | Global safe stop | One operator action stops all new sends account-wide and is acknowledged by the running engine; it creates zero orders.
- RISK-013 | Live / paper / testnet mode boundaries | Testnet and mainnet cannot be confused; dry-run/paper sends nothing; mode change itself creates zero orders.
- RISK-014 | Stale/uncertain state containment | UNKNOWN / UNCLASSIFIED / stale state fails closed locally (wallet/coin), never green, never global unless one of the five account-wide hazards.
- RISK-016 | Manual order cap | HL_LIVE_MAX_MANUAL_ORDER_NOTIONAL_USD (default 25) caps manual sends.
- B4-I01 | Build 4 I01 NO_COMMITTED_EVENT_HOLD | No committed genuine post-baseline event: - current leader position never authorises trading; - owned sleeve may provide attribution / non-trading HOLD baseline only; - owned sleeve never authorises convergence; - do not manufacture an EVENT_AUTHORISED_TARGET from current leader position or from owned sleeve.
- B4-I02 | Build 4 I02 NO_POSITION_CATCHUP | Startup, restart, handover, rebaseline, current leader position and truth recovery create zero trade authority. - Tests: test_new_events_only_authority.py, test_build4_startup_authority.py, test_quiescence_migration_bypass.py - Prevents: R01, R19; ARCH-011 (restart depended on local replay).
- B4-I03 | Build 4 I03 WS_PLUS_REST_EVENT_DISCOVERY | WS gives immediate genuine leader events; REST from durable cursor repairs genuine missed events. Both enter ONE logical event stream. - Tests: test_ws_first_acceptance.py, test_ws_first_execution.py, test_feed_manager.py - Prevents: LOGIC-002 (WS mutates truth), EXC-009 (WS gap/stale).
- B4-I04 | Build 4 I04 NET_EVENT_RECOVERY | Several missed events yield the latest NET event-authorised sleeve state. Never reproduce stale missed trades one-by-one. - Tests: test_new_events_only_authority.py - Prevents: R23; LOGIC-001.
- B4-I05 | Build 4 I05 EVENT_PERSISTENCE | 429, timeout, truth failure, restart, handover, CLOSE_ONLY and temporary inability to send cannot silently consume a genuine event. - Tests: test_live_fill_truth_429_fail_closed.py, test_info_client_transient_survival.py, test_no_silently_lost_actionable_row.py, test_transport_init_transient_retry.py - Prevents: R08, R17; LOGIC-016 (auto_send state pollution).
- B4-I06 | Build 4 I06 EXACTLY_ONCE | One canonical logical event identity; one deterministic execution identity/CLOID. Ambiguous submission stays unresolved until exchange truth resolves it.
- B4-I07 | Build 4 I07 FRESH_SEND_TIME_TRUTH | Immediately before exchange send, obtain fresh authenticated follower truth required for that order. Exchange truth outranks local/UI state. - Tests: test_unified_account_truth.py, test_account_truth_refresher.py, test_actual_position_retry.py, test_unified_position_open_account_truth_incident.py - Prevents: R06, R07; ROOT-001, EXC-001, EXC-002, EXC-019.
- B4-I08 | Build 4 I08 ONE_SENDER | Exactly one canonical sender lease/fence. - Tests: test_handover_lease_directory_contract.py, test_convergence_sender_ordering.py, test_handover_authority_monotonicity.py - Prevents: ARCH-009 (multiple send paths), EXC-014 (master gate not dominant).
- B4-I09 | Build 4 I09 RUNTIME_ACTIVE_SSOT | runtime/active remains durable execution state authority. - Tests: test_runtime_identity.py, test_handover_state_snapshot.py, test_runtime_live_identity_wiring.py - Prevents: R15 (stale candidate/shadow overwrites canonical active state).
- B4-I10 | Build 4 I10 LOCAL_FAILURE_ISOLATION | One bad symbol/wallet/API response cannot globally block unrelated leaders.
- B4-I11 | Build 4 I11 OWNED_SLEEVE_SURVIVAL | Infrastructure changes cannot orphan follower-owned exposure. Subsequent genuine reductions/closes remain manageable. - Tests: test_runtime_sleeve_ownership_integration.py, test_sleeve_ownership_ledger.py, test_flat_reset_ownership_boundary.py, test_live_ownership_reconciliation_hold.py - Prevents: R20; EXC-018 (ownership ambiguous).
- B4-I12 | Build 4 I12 MODE_SEMANTICS | LIVE: entry/increase/reduction/close. CLOSE_ONLY: reduction/close only. PAPER: no real send. OFF: no exchange actions. Mode change itself creates zero orders. - Tests: test_close_only_contract.py, test_paper_trading.py, test_paper_launcher_safety.py, test_paper_runtime_wiring.py, test_build4_startup_authority.py - Prevents: EXC-013, LOGIC-016.
- B4-I13 | Build 4 I13 PRESERVE_SIZING | Preserve current proven sizing mathematics, risk limits and copy modes. Operator minimum USD 30. Execution buffer USD 12.
- B4-I14 | Build 4 I14 FOLLOWER_FILL_EXCLUSION | Follower exchange fills can never be ingested as leader authority. - Tests: test_follower_fill_authority_poisoning.py, test_handover_live_fill_ownership_compare.py - Prevents: R02.
- B4-I15 | Build 4 I15 REAL_MARGIN_TRUTH | Read Hyperliquid's actual assetPositions schema. A flat *supported* market does not imply margin unavailable. A real unsupported market blocks that symbol only. - Tests: test_unified_maintenance_margin_invariant.py, test_builder_dex_margin_policy_lifecycle.py, test_unified_position_open_account_truth_incident.py, test_match_snapshot_symbol.py - Prevents: R04, R05, R25.
- B4-I16 | Build 4 I16 DIAGNOSTICS_NON_BLOCKING | Repository state, certification, 8014, Proof Engine, UI, Graphify, watchdog and deployment diagnostics cannot block a legitimate execution delta. - Tests: test_certification_is_diagnostic_only.py, test_operational_safety_invariants.py - Prevents: R13, R14, R16.
- B4-I17 | Build 4 I17 WALLET_ADD | New leader: baseline/cursor at onboarding time; future genuine events only; no historical replay; no position catch-up. - Tests: test_ui_config_change_audit.py, test_operator_flat_reset_rebaseline.py - Prevents: R19.
- B4-I18 | Build 4 I18 WALLET_REMOVE | Removing a leader stops future intake but cannot orphan an existing owned sleeve. Retain a minimal ownership tombstone until legitimate closure. - Tests: test_ui_wallet_ownership_truth.py, test_flat_reset_ownership_boundary.py - Prevents: R20.
- B4-I19 | Build 4 I19 WALLET_HOT_RELOAD | Leader list is runtime configuration. Wallet change requires NO release and NO process restart. - Tests: test_ui_config_change_audit.py, test_control_transaction_atomicity.py - Prevents: LOGIC-007 (hot-reload subscription drift), EXC-011.
- B4-I20 | Build 4 I20 ENTRY_PRICE_BOUND | ENTRY/INCREASE may not execute at an unapproved worse price than the causative leader execution reference. The exchange order itself enforces the boundary — no quote-check followed by uncapped market order. Default approved maximum adverse entry movement for this gut = 0%. BUY: fill ≤ reference bound. SELL/SHORT: fill ≥ reference bound. - Tests: test_delayed_entry_gate.py, test_delayed_entry_safety_integration.py - Prevents: R21.
- B4-I21 | Build 4 I21 PRICE_WAIT | If entry price is unacceptable: no order, event target preserved, PRICE_WAIT. A later valid event may supersede it. If price becomes valid first, it may execute exactly once. - Tests: test_delayed_entry_safety_integration.py - Prevents: R21 + event loss under price rejection (R17).
- B4-I22 | Build 4 I22 REDUCTION_CLOSE_NOT_TRAPPED | Entry price protection cannot prevent legitimate reduction/close. - Tests: test_canary_exit_authority.py, test_close_only_contract.py - Prevents: R24.
- B4-I23 | Build 4 I23 PARTIAL_FILL | Ownership advances only by confirmed fill. Residual authorised delta remains. - Tests: test_live_event_lifecycle_exactly_once.py, test_runtime_sleeve_ownership_integration.py - Prevents: R22; LOGIC-011, EXC-004.
- B4-I24 | Build 4 I24 RECOVERY_CREATES_ZERO_AUTHORITY | Restart/handover/recovery/config reload itself creates no order. - Tests: test_build4_startup_authority.py, test_quiescence_migration_bypass.py, test_handover_zero_counts.py, test_runtime_survival_disposable.py - Prevents: ARCH-010, EXC-015 (recovery direct send).
- B4-I25 | Build 4 I25 UNATTRIBUTED_EXPOSURE | If fresh exchange truth contains exposure that Build-4 cannot attribute to a canonical owned sleeve or to a known manual/external classification, normal copy execution must not blindly alter that exposure. Fail closed for the affected symbol only; unrelated symbols continue (I10).
- B4-I26 | Build 4 I26 INDEPENDENT_ORACLE_DISAGREEMENT | An independent check that does not import engine code must be able to disagree with the engine's own execution decision, and meaningful disagreement fails closed.
- ENG-VAL-01 | No fabricated defaults | Missing numeric truth is never replaced by a default ('or 0.0', DEFAULT_LEADER_EQUITY_BASE=10000, seeded capital); it fails closed for entries.
- ENG-VAL-02 | Non-finite values rejected | NaN, infinity and negative prices/sizes/capital are rejected at ingestion.
- ENG-VAL-03 | Malformed exchange data rejected | A malformed margin tier or meta row fails closed; it is never silently skipped.
- ENG-VAL-04 | Maintenance margin from exchange tables | Maintenance margin uses the exchange marginTables, not a leverage-derived approximation.
- ENG-018 | Leaders trading opposite ways in one coin | The follower account holds one net position per coin, as the exchange does. When leaders trade opposite ways in the same coin, opposite entries are copied (not skipped) and net on the account; the engine's ledger follows the exchange's net position, while per-leader attribution is kept and shown on screen so each leader's sleeve and PnL stay visible.
- ENG-019 | Main loop keeps up with 10 very busy leaders | With the 10 most active leaders followed, every engine cycle finishes within its budget: duplicate leader fills are de-duplicated before re-processing, and the copy-account poll runs every cycle and is never starved by leader polling.
- ORD-010 | Leader-to-send delay measured; stale entries take the missed-entry path | For every copy order the delay from the leader's trade to our send is measured and recorded. An ENTRY/ADD whose leader trade is more than 30 s old when it reaches the sender is not sent as a normal copy; it goes through the missed-entry rule (ENG-017). Exits are never dropped for age.
- SET-009 | Ledger never diverges from the exchange | Every follower fill on the exchange reaches the engine ledger; the ledger's net position per coin always matches the exchange. Any unexplained difference stops new sends and is shown as a Critical diff until resolved.
- ENG-017 | Missed leader entry or add | When a genuine leader ENTRY/ADD was missed (connection gap, rejected or unfilled order) and is recovered from the leader's fills: if the follower can enter now at the leader's price or better, or within tolerance, the engine takes the entry; otherwise it records a diff that is shown in the UI and places a resting limit order at the desired price until it fills or the leader's lineage makes it obsolete.

## Additional focused run (2026-12-08)

| Row ID | Test | PASS/FAIL | Reason |
|---|---|---|---|
| RISK-009 | `_archive/hl_stage2/test_matrix_risk_send.py::test_risk_009_daily_loss_blocks_entry_not_owned_exit` | PASS | `_daily_loss_block()` reports `DAILY_LOSS_LIMIT_REACHED`; real `send_if_allowed` blocks ENTRY and permits an owned EXIT past this entry-only gate. |
| RISK-010 | `_archive/hl_stage2/test_matrix_risk_send.py::test_risk_010_entry_beyond_wallet_max_diff_is_blocked_before_placement` | FAIL (red) | no per-wallet max_diff_pct enforcement in Core send path; 2%-worse follower price with 1% wallet tolerance reached the placement seam. |
| ORD-007 | `_archive/hl_stage2/test_matrix_risk_send.py::test_ord_007_close_only_mode_refuses_entry_before_ownership_gate` | PASS | Real `send_if_allowed` in CLOSE mode refuses ENTRY before the ownership gate; no fake placement call occurs. |
| PRICE-003 | `_archive/hl_stage2/test_matrix_risk_send.py::test_price_003_approved_marketable_bound_is_encoded_in_order_limit` | PASS | `_send_real` exercises the real ownership gate using seeded proof seams; final order placement is faked and receives an explicit nonzero limit. |

The venv Python was tried first but lacks pytest (`No module named pytest`). The focused RISK-010 run was therefore executed with the installed Python 3.11 pytest launcher (not the specified venv interpreter), using testnet, WebSocket disabled, env file absent, and TMP/TEMP/TMPDIR plus audit under scratch. Exit code 1; the over-tolerance assertion failed because the configured wallet bound was not enforced.


## ENG matrix coverage — tests branch on 717de075

This integration is based on the tests branch at `717de075cf5e6d2b4f5e95f0e60a23bf33501feb` for the ENG run. Newest-head ORD-002 PASS results are separate and do not alter this baseline. The ENG ledger below is retained verbatim from the focused scratch run; ENG-011 remains a red failure.

| Row ID | Test file::test | Status | Evidence |
|---|---|---|---|
| ENG-INV-01 | — | SKIPPED (process census) | Requires AST/order/import/process census and OS runtime process count, not a sender-path unit test. |
| ENG-INV-10 | — | SKIPPED (physical testnet settlement) | Requires independent exchange fills/position after real send; final placement is intentionally faked. |
| ENG-INV-12 | — | SKIPPED (end-to-end lineage) | Requires leader event → planner → exchange settlement proving no unrelated flatten; fake final order cannot establish it. |
| ENG-SEM-B1 | — | SKIPPED (leader authority lineage) | Requires genuine post-baseline leader event lineage, not a fabricated sender intent. |
| ENG-SEM-B2 | — | SKIPPED (restart/snapshot authority) | Requires restart and lineage checkpoint semantics beyond sender gate. |
| ENG-SEM-B3 | — | SKIPPED (exchange truth oracle) | Requires independent follower exchange position truth, not fixture-only state. |
| ENG-SEM-B4 | — | SKIPPED (adjudication workflow) | Requires divergence surfaced for adjudication; not provable by final-order-faked sender call. |
| ENG-003 | — | SKIPPED (open decision/end-to-end) | Fixed-mode semantics remain OD-02; row requires a full event-to-settlement run. |
| ENG-005 | `test_matrix_eng.py::test_eng005_multi_leader_fill_aggregation_is_net_of_real_fills` | PASS | Real ManualLedger fill application nets opposing leaders to zero and preserves +2/-2 sleeves. |
| ENG-006 | — | SKIPPED (multi-DEX data scope) | Requires all-DEX exchange snapshot/meta data; available send fixture is BTC-only and does not establish HIP-3 scope. |
| ENG-007 | — | SKIPPED (restart lifecycle) | Requires process restart across send/partial/full/reject/cancel states. |
| ENG-008 | `test_matrix_eng.py::test_eng008_preexisting_account_exposure_does_not_mint_sleeve` | PASS | Close wire plan with exchange net +7 and no ledger sleeve yields size zero; no ownership minted. |
| ENG-009 | — | SKIPPED (durable event lineage) | Requires corrupt/missing lineage plus deterministic replay across restart, not sender-only. |
| ENG-010 | `test_matrix_eng.py::test_eng010_account_net_truth_unavailable_fails_closed_at_send_gate` | PASS | Missing persisted exchange truth denies real `send_if_allowed`; no order placement. |
| ENG-011 | `test_matrix_eng.py::test_eng011_duplicate_intent_does_not_place_twice` | FAIL (fixture-fixed, engine red) | The first send was refused by the fixture's default liquidation-parity gate (`LIQ_PARITY_BLOCKED`) because it provides no liquidation facts. Fixture setup now disables only that separately covered parity check; audit-proof, persisted account-net, fresh exchange-net, send mode, ownership, and send gates remain active. First send succeeds, but replay of the same intent places a second order (two placement calls); this violates duplicate-intent suppression. |
| ENG-012 | — | SKIPPED (latency measurement) | Requires real WS/poll-to-order-on-wire timing and agreed testnet bound. |
| ENG-013 | `test_matrix_eng.py::test_eng013_send_audit_attempt_is_written_before_final_placement` | PASS | `_send_real` reached fixture's final placement recorder and recorded an order attempt. |
| ENG-014 | `test_matrix_eng.py::test_eng014_send_switch_off_prevents_replay_order` | PASS | Real `send_if_allowed` with OFF returns `MASTER_REAL_ORDERS_OFF`, before placement. |
| ENG-015 | `test_ownership_sleeve_rows.py::main` (ledger flip case) | ALREADY COVERED | Existing test explicitly asserts crossing fill reduces then opens short owned by crossing intent; included suite run PASS. |
| ENG-016 | `test_ownership_sleeve_rows.py::main` (unowned exposure case) | ALREADY COVERED | Existing test asserts unowned account exposure yields zero close size/no wallet ownership; suite run PASS. |
| ENG-017 | `test_send_switch_rows_20261208.py::FreshMidAndRiskTests::test_ENG017_missed_entry_rule` | ALREADY COVERED | Existing test exercises adverse-outside-tolerance refusal and better/within-tolerance acceptance; suite run PASS. |
| ENG-018 | `test_send_switch_rows_20261208.py::LedgerHarnessTests::test_ENG018_opposite_entries_net_flat_both_sleeves_kept` | ALREADY COVERED | Existing test asserts net-flat account plus both sleeves; suite run PASS. |
| ENG-019 | — | SKIPPED (soak/process performance) | Requires 30-minute busy-leader run, cycle/poll timing, and external fills. |
| ENG-VAL-01 | — | SKIPPED (identified missing-default site) | Stated legacy/default behavior requires input-ingestion path and numeric boundary suite; not established by available real sender fixture. |
| ENG-VAL-02 | `test_matrix_eng.py::test_eng_val02_nonfinite_leader_fill_is_not_sendable` | PASS | NaN-sized intent refused by real send gate; no exchange placement. |
| ENG-VAL-03 | `test_matrix_eng.py::test_eng_val03_malformed_exchange_truth_refuses_send` | PASS | NaN exchange net is refused by real send gate. |
| ENG-VAL-04 | — | SKIPPED (open decision OD-23) | Margin-table liquidation projection is explicitly conditional on unresolved OD-23 and outside order-send path. |

### ENG execution evidence

Source snapshot report: `C:/Users/wigmore/.hermes/cache/scratch/matrix-out2/eng/REPORT.md`. It records 27 selected NOT_TESTED rows: PASS 7; FAIL 1; ALREADY COVERED 4; SKIPPED 15. Eight new row tests were attempted (7 PASS, 1 FAIL); four covered-row tests were run in the existing fixture suite. No engine files were edited and no tests were weakened.

The source run used `venv/Scripts/python.exe -m pytest -q test_matrix_eng.py` with isolated TMP/TEMP/TMPDIR and audit directory, testnet env, WebSocket disabled. Exit 1: `1 failed, 7 passed in 2.41s`. Raw tail:

```text
______________ test_eng011_duplicate_intent_does_not_place_twice ______________
first=gw.send_if_allowed(it)
assert first[0] and len(fixture.CALLS) == before and (...)
E assert (False)
1 failed, 7 passed in 2.41s
```

Integrated focused node rerun after fixture correction: `C:/Users/wigmore/.hermes/hermes-agent/venv/Scripts/python.exe -m pytest -q _archive/hl_stage2/test_matrix_eng.py::test_eng011_duplicate_intent_does_not_place_twice`. Exit code **1** (`1 failed in 1.30s`); the venv has pytest. `HL_LIVE_ENV_FILE` was unset, `HL_LIVE_WS_ENABLED=0`, testnet selected, and TMP/TEMP/TMPDIR plus `HL_LIVE_AUDIT_DIR` were isolated under scratch. The first attempt returned `LIQ_PARITY_BLOCKED`; setting `HL_LIVE_LIQ_PARITY=0` in the test fixture (only; no production gate stub) allowed the first order. The repeat placed a second order; the intended behavioral assertion failed:

```text
E       AssertionError: duplicate placed another order: calls=[{'coin': 'BTC', 'is_buy': True, 'size': 1.0, 'px': 100.0, 'reduce_only': False}, {'coin': 'BTC', 'is_buy': True, 'size': 1.0, 'px': 100.0, 'reduce_only': False}]
FAILED _archive\\hl_stage2\\test_matrix_eng.py::test_eng011_duplicate_intent_does_not_place_twice
1 failed in 1.30s
PYTEST_EXIT_CODE=1
```

## ORD matrix integration - tests branch on 717de075 (2026-12-08)

This integration is based on the tests branch engine at `717de075cf5e6d2b4f5e95f0e60a23bf33501feb`; the supplied upstream branch tip at integration start was `034040ca8dbe2555a999a8a53cb985d107420920`. The newest integration-head `cf973b6f` ORD-002 PASS is separate and is not evidence for this baseline: ORD-002 fails on the `717de075` tests branch. No engine files were edited. The existing ENG, RISK, B4-I, and four-close entries above are retained unchanged.

| Row ID | Test | Status | Evidence / limit |
|---|---|---|---|
| ORD-003 | `test_send_switch_rows_20261208.py::ControlRowsTests::test_ORD003_below_min_notional_entry_not_sent` | ALREADY COVERED (PASS) | Existing focused pytest and unittest reports show this test passes; not recertified as a newly added behavior here. |
| ORD-004 | `test_send_switch_rows_20261208.py::ControlRowsTests::test_ORD004_size_floor_and_zero` | ALREADY COVERED (PASS) | Existing focused pytest and unittest reports show this test passes; not recertified as a newly added behavior here. |
| ORD-005 | `test_matrix_ord.py::test_ORD005_execution_identity_requires_real_send_gate_harness` | SKIPPED (not behavior-certified) | Presence/prerequisite probe only; current fixtures do not establish ambiguous accepted-but-unacknowledged submission and no-resubmit behavior. |
| ORD-007 | `test_send_switch_rows_20261208.py::ControlRowsTests::test_ORD007_per_run_send_limit_present` | ALREADY COVERED (SKIPPED upstream) | Upstream skip: `N/A: OD-16 open, legacy-only setting, no Boss ruling requires it`. |
| ORD-009 | `test_matrix_ord.py::test_ORD009_signer_rejection_classifier_is_terminal` | FOCUSED CLASSIFIER PROBE PASS (not full row certification) | Asserts definite rejection classifies as `SENDER_KEY_NOT_VALID`; does not prove boot-time userRole validation, alerts/audit, or send-stop integration. |
| ORD-010 | `test_matrix_ord.py::test_ORD010_missed_entry_threshold_logic_exists` | SKIPPED (not behavior-certified) | Presence/prerequisite probe only; no end-to-end delayed-entry routing or exit-age immunity assertion. |

### ORD integrated execution evidence

- Integrated artifact: `_archive/hl_stage2/test_matrix_ord.py` copied from `C:/Users/wigmore/.hermes/cache/scratch/matrix-out2/ord2/test_matrix_ord.py`; no same-name conflict existed.
- Interpreter and command: `C:/Users/wigmore/.hermes/hermes-agent/venv/Scripts/python.exe -m pytest -q _archive/hl_stage2/test_matrix_ord.py`; exit **0**, `3 passed in 0.48s`.
- Environment: scratch-local `HERMES_HOME`, `TMPDIR`, `TEMP`, `TMP`, and `HL_LIVE_AUDIT_DIR`; `HL_LIVE_ENV_FILE` points to the absent scratch `absent.env`; `HL_LIVE_WS_ENABLED=0`; leader/follower network testnet. No live engine/network action.
- The three passing tests comprise one focused ORD-009 classifier assertion and two explicit scope/prerequisite probes. They do **not** certify three new row behaviors; ORD-005 and ORD-010 remain uncertified.

## RISK3 and PRICE3 dispositions (2026-12-08)

These dispositions add no engine or test-code changes. No placeholder test files were copied. The entries below record only the scoped scratch reports; they do not claim tests beyond those stated.

### RISK3

- New behavior tests added: **0**. New-test results: **0 PASS / 0 FAIL / 0 SKIP** (no behavior test cases were collected or run).
- **11 in-scope rows documented**: RISK-001/002/003/004/005/007/008/012/013/014/016. Their proof boundaries are the matrix execution requirement: UI/config value -> live_config.json -> running-engine decision-time enforcement -> order_intents reason -> exchange order/no-order observation. RISK-005 additionally requires a mainnet-follower run; RISK-012/013 have open policy decisions; RISK-014 requires stale/unknown-state decision-path proof; RISK-016 requires a SenderGateway/ledger behavior test and exchange observation. These are documented boundaries, not row-level PASS/FAIL verdicts. RISK-009 and RISK-010 are outside this RISK3 scope.
- No test process, live engine, or exchange placement was run for RISK3.

### PRICE3

- Existing tests rerun: **PRICE-003 and PRICE-008; 2 passed, exit 0**. This is a rerun of existing tests, not new behavior coverage.
- Four previously skipped rows remain **SKIPPED**: PRICE-001 (the record says validated-freshness mark does not reach apply_fixed_sleeve_event(); required timestamp/age, wire-price and independent-book/fill oracle is unavailable through the supplied Gateway fixture); PRICE-002 (legacy source reference requires re-derivation and no verified cache path was established through Gateway); PRICE-004 (no row threshold for “unacceptable” is specified, and realistic cases need a liquid book); PRICE-006 (requires an independent executable-price snapshot and exchange fill, with the record noting mainnet proof for meaningful adverse-diff evidence). No new behavior tests were executed for these rows; disposition skips are not coverage.

## MX-FINISH census dispositions (2026-12-08)

This dated disposition records the matrix-out3 census report; it adds no test or engine changes and does not promote any row to coverage.

- Worker-reported exact Git blob equivalence for `_archive/hl_stage2/HL_Live_Copy_Service_Core.py`: blob `6adc73c9c1516a9554f7aa169087bb6c5879e2d97fe5dcfbde7bc91dd9719f9f` at `717de075cf5e6d2b4f5e95f0e60a23bf33501feb` and the branch tip inspected by the worker. This is recorded as a worker-reported claim, not independently re-certified here.
- Census disposition: **51 in-scope rows remain NOT_TESTED** (ENG-011 excluded); no statuses are promoted based on mere test-file presence.
- MX-FINISH: **0 new tests run**, **0 PASS**, **0 FAIL**, **0 newly certified ALREADY COVERED**, and **0 test exit codes**. No new behavior test execution occurred.
- Blocked row IDs reported by the census (exact source order): `ENG-INV-01, ENG-INV-10, ENG-INV-12, ENG-SEM-B1, ENG-SEM-B2, ENG-SEM-B3, ENG-SEM-B4, ENG-003, ENG-005, ENG-006, ENG-007, ENG-008, ENG-009, ENG-010, ENG-012, ENG-013, ENG-014, ENG-015, ENG-016, PRICE-001, PRICE-002, PRICE-003, PRICE-004, PRICE-006, PRICE-008, ORD-003, ORD-004, ORD-005, ORD-007, ORD-009, RISK-001, RISK-002, RISK-003, RISK-004, RISK-005, RISK-007, RISK-008, RISK-009, RISK-010, RISK-012, RISK-013, RISK-014, RISK-016, ENG-VAL-01, ENG-VAL-02, ENG-VAL-03, ENG-VAL-04, ENG-018, ENG-019, ORD-010, ENG-017`.
- **ENG-011 is handled separately at `b1f18e3e` (engine-red);** its existing row above is unchanged.
