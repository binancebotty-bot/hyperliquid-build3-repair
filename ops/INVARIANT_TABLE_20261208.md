# Invariant gap table — 2026-12-08

## Why the matrix and harness did not catch the incidents

**(a) Four closes sold the same sleeve:** The matrix has no requirement for aggregate close quantity reserved across concurrent/in-flight, resting, or filled-but-not-booked closes. Its nearest rows cover attributed exit sizing (TN-F04) or general orders/settlement, not cumulative per-sleeve close capacity. The harness entry `test_inv12_convergence_preserves_unrelated_inventory` is a source-string guard: it checks that the convergence helper and `actual_net`/`desired_net` names exist; it does not call the close planner or model four concurrent closes. The targeted base test `test_close_sleeve_cap_red.py` checks one planned close against one current sleeve value, not four closes sharing that sleeve. Therefore the defect had no matching matrix row/test assertion; it was not a valid matrix PASS.

**(b) Convergence acted on ownership it did not have:** A related row does exist: ENG-008 says baseline exposure not engine-owned is never altered by convergence; B4-I01/B4-R01 also cover unauthorized current-position/seed authority. At `ad532a1f`, these rows are `NOT_TESTED` in `run_status.csv`, not a wrongly passing certification result. The local harness's ENG-INV-12 source guard passed, but its assertions only check for helper/name strings; that is an inadequate proxy for ENG-008/B4-I01 behavior, not evidence those records passed. So: row exists for unrelated inventory and authority, but it was not run as a behavioral/independent-oracle certification test and did not pass wrongly in the status ledger. The independent exchange-oracle and replay proofs remain missing.

## Gaps and evidence

| Rule | Enforcing file:line | Named per-leader test | Result | GAP |
|---|---|---|---|---|
| Each close must be capped to the engine-owned sleeve; no close may sell another leader's or unowned quantity. | `C:/Users/wigmore/trading_stack/BOSS_RULES.md:35`; `ops/BOSS_RULES_CHECKLIST.md:9`; `_archive/hl_stage2/HL_Live_Copy_Service_Core.py:6665-6681` | `test_close_size_is_capped_to_sleeve_when_ledger_is_current`; `test_close_size_is_capped_to_sleeve_when_ledger_may_lag` (`test_close_sleeve_cap_red.py:72-76`) | **PASS, limited** — focused run passed both; 8/8 named targeted tests passed with `HL_ENABLE_LIVE_SEND=0` | No test on this base asserts four concurrent closes cumulatively stay ≤ one sleeve, including resting/in-flight/filled-unbooked amounts. Per-close cap alone is insufficient. |
| A close with no provable owned sleeve must not create reverse exposure; ownership checks must not silently convert an unowned close into a sell. | `C:/Users/wigmore/trading_stack/BOSS_RULES.md:35`; `_archive/hl_stage2/HL_Live_Copy_Service_Core.py:4517,4733` | `test_close_held_no_ownership.py` (named tests include held resend/flat-account handling; targeted run) | **PASS, limited** — targeted test passed; included in 8/8 result | No test proves every close entry path, retry and recovery path is blocked without ownership while genuine owed closes remain deliverable; no independent fill/position oracle. |
| Convergence may alter only its authorized, engine-owned per-leader sleeve; baseline/unattributed exposure is not trade authority. | `certification/certification_matrix.csv` ENG-008 (row 27); `.../MASTER_PRODUCT_INVARIANTS_AND_CERTIFICATION.md:69-75,110-112`; `C:/Users/wigmore/trading_stack/BOSS_RULES.md:35,39-40` | `test_inv12_convergence_preserves_unrelated_inventory` (`certification/test_core_invariants.py:91-95`); closest behavioral test `test_converge_close_behaviour.py` (per-leader sleeve cases) | **NOT_TESTED for ENG-008 in run_status.csv**. Source guard is not behavioral proof. Targeted converge-close suite passed as part of 8/8. | No executed test uses an independent exchange oracle to show unauthorized baseline remains unchanged across replay/restart/convergence; the source guard only checks symbol presence. |
| Current position, restart or owned sleeve alone cannot mint a convergence target; require genuine committed leader-event authority. | `certification/certification_matrix.csv` B4-I01 and B4-R01 (rows 340, 366); `.../MASTER_PRODUCT_INVARIANTS_AND_CERTIFICATION.md:69-75,110-112` | `test_idle_no_post_baseline_event.py`; `test_root_001_authority_target_enforcement.py`; `test_owned_sleeve_not_flattened_by_seed_target.py` (listed in B4-I01 prior evidence) | **NOT_TESTED** in `run_status.csv` at `ad532a1f` | Named prior-evidence tests are not a result on this commit. Need replay/restart execution proving no order/target without a committed genuine event and an independent oracle. |
| Every relevant close/order must remain bounded against cumulative actual, in-flight and resting exposure; intent identity must not evade the cap. | `_archive/hl_stage2/HL_Live_Copy_Service_Core.py:6726-6775`; `ops/BOSS_RULES_CHECKLIST.md:9` | `test_close_sleeve_cap_red.py` (three named tests) | **Partial PASS** — single-intent cases pass; no four-close test exists in this base test file | Add a behavioral per-leader test for four distinct close intents, including resting and fill-not-booked states; assert the sum of planned/sent quantity never exceeds owned sleeve. |
| Certification PASS requires exact-commit executed evidence; unit/source checks do not set certification result. | `certification/MASTER_PRODUCT_INVARIANTS_AND_CERTIFICATION.md:67-75`; `certification/README.md:11-23` | ENG-008, B4-I01, B4-R01 result records in `certification/run_status.csv` | **NOT_TESTED** at this commit | `C:/Users/wigmore/AppData/Local/Temp/claude/s/840157676443/scratchpad/suite_base.txt` is absent. The requested historical `git show 1bd1273d:plan/HARNESS_INVENTORY_2026-11-19.csv` failed: that path does not exist in the commit. Do not infer or reconstruct either artifact. |

## Run record and limits

- Base identity checked: `ad532a1fa36990deac6a70be7687d5ea76af2e36`, branch `docs/invariant-table-20261208`.
- Since `suite_base.txt` was absent, ran only the targeted named tests: `HL_ENABLE_LIVE_SEND=0 C:/Users/wigmore/AppData/Local/Python/pythoncore-3.14-64/python.exe -m unittest test_close_sleeve_cap_red test_close_held_no_ownership test_converge_close_behaviour` from `_archive/hl_stage2`.
- Raw result: `Ran 8 tests ... OK`, exit code 0. This was an offline unit run, not testnet certification, not evidence of exchange fills, and not proof of four simultaneous closes.
- Certification status was read without regeneration: `run_status.csv` reports ENG-008, B4-I01 and B4-R01 `NOT_TESTED`. The status file is historical (run1/run3 from October), so its entries are not a December 8 execution.
- The harness inventory requested from commit `1bd1273d` is unavailable at the specified path; the command returned `fatal: path 'plan/HARNESS_INVENTORY_2026-11-19.csv' does not exist in '1bd1273d'`.
- No keys or `.env` were read. No orders, network calls, engine start, mainnet access, protected port/config access, or issue access were performed. Matrix, status, generator and harness inventory were not rebuilt or modified.

## 2026-12-08 update

This section records the later focused evidence and supersedes any broader interpretation of earlier limited PASS rows above. The docs branch base for this update is `7fbee86c9ac66da7745c0ccddb24bf823f63f3a7` (the current remote tip resolved with `ls-remote`; unchanged from the previously known tip). The Hermessuperseded branch `docs/invariant-table-hermes-20261208` at `d09a81dddb8718229c1a626acd5760a925584e5f` is not the base.

| Invariant / probe | Verified result | Status / limit |
|---|---|---|
| Held close (line 9) | On newest reviewed integration head `cf973b6f0c73977b5c4d336369bc14c1f55e0031`, `test_close_held_no_ownership.py::test_held_close_writer_and_resend` passed (1 passed); zero-sleeve/no-ownership is held and later resend remains authoritative. | **SCOPED PASS** — applies to held-close criterion only; not full-surface certification. The `717de075cf5e6d2b4f5e95f0e60a23bf33501feb` FAIL is historical. |
| ORD-002: close intent not reduce-only | At `cf973b6f0c73977b5c4d336369bc14c1f55e0031`, `test_send_switch_rows_20261208.py` passed **30 passed, 2 skipped**, including `test_ORD002_close_not_reduce_only_by_label`; `_close_wire_plan` defaults not reduce-only by label (lines 6776–6784 per review). | **SCOPED PASS** — applies to ORD-002 criterion only; not full-surface certification. The `717de075cf5e6d2b4f5e95f0e60a23bf33501feb` FAIL is historical. |
| Four distinct closes / cumulative sleeve bound | `ad532a1f` FAIL: four orders sold `0.004` against owned `0.00154`. At `717de075cf5e6d2b4f5e95f0e60a23bf33501feb`, the four-close probe PASSed with one order; mutation proof disabled `_pending_exit_blocked` and made both tests red (oversell), then restored it and both tests green (`R4_mutation.md`). | Probe and guard mutation are supported by the supplied R4 run record; this is focused offline evidence, not exchange certification. |
| Matrix branch coverage | Remote tip at run time: `98dd52fad45f7ebd29261ae6e6a4ead49808ff7d`. `docs/MATRIX_TEST_REPORT_20261208.md` reports B4-I22 plus four focused risk/send probes. | Coverage remains narrow; no 10-row matrix certification. **RISK-010 / ENG-017 red test verified** at tests tip `fd74eb78eb736540ba67ceaa34f18039d8d760d9`: `_archive/hl_stage2/test_matrix_risk_send.py::test_risk_010_entry_beyond_wallet_max_diff_is_blocked_before_placement` configures `max_diff_pct=0.01`, allows an in-tolerance control placement, then asserts an over-tolerance entry is rejected with `ENTRY_BLOCKED_MAX_DIFF_PCT` before placement (lines 34–72). The review/task evidence identifies the red outcome: an entry beyond wallet max_diff_pct reached placement and `ORDER_FILLED`, so **ENG-017 is not enforced**. This is a red test/failure, not an enforcement PASS. |
| Reservation release / held-close / ORD-002 review | Newest reviewed integration head: `cf973b6f0c73977b5c4d336369bc14c1f55e0031`. Review found reservation release correct for no-call/reject/fill/resting outcomes; ambiguous/unresolved outcomes retain reservation. Held-close passed (1 passed); `test_send_switch_rows_20261208.py` passed 30 passed, 2 skipped including ORD-002. | **SCOPED PASS** for these requested criteria only. NOT full-surface certification: broader changed-test sweep incomplete, with unrelated failures/environment blocks not fully baseline-compared. |
| `ops/BOSS_RULES_CHECKLIST.md` | Absent from the winning base tree `7fbee86c9ac66da7745c0ccddb24bf823f63f3a7` (verified with `git ls-tree`). | Do not cite this checklist as present on the winning base. The `ad532a1f` object was not available from the remote fetch, so absence specifically at that historical SHA is not independently established here. |

Graphify provenance check: the checked-out graph artifact says `built_at_commit=81c394bd30329606c5dfd5d8be81c2eaa2106890`, not this docs base, so it is stale and was not used for structural claims; this documentation-only update was based on bounded Git tree/file inspection.


## 2026-12-08 addendum — integrated matrix tips and INTEG return

The newest reviewed integration tip is `53c169940b4fe6613d4f12e377bb0a46bcb860e2` (**RETURN**). This supersedes `cf973b6f0c73977b5c4d336369bc14c1f55e0031` only as the latest integration disposition; the earlier scoped PASS findings remain historical and scoped, not current acceptance. On delta `53c169940b4fe6613d4f12e377bb0a46bcb860e2`, scoped tests passed: held-close (1), ORD-002 suite (30 passed, 2 skipped), reservation release (2), lifecycle (12), and four-close (2). These results do not override the must-fix findings:

- Core `5057–5058`: fail-open reservation release when `send()` raises; no exchange outcome is established.
- Core `6431–6433`: malformed/missing status `order` is treated as absent; unreadable status is not proof the order cannot fill.

`cf973b6f0c73977b5c4d336369bc14c1f55e0031` scoped PASS remains historical/scoped only.

### Integrated matrix tip record

| Tip / row | Evidence and disposition |
|---|---|
| ENG `034040ca8dbe2555a999a8a53cb985d107420920` | ENG-011 **RED**. |
| ORD `f8b03dac5c92c8026eea2c0682d410046fb79b21` | Probes are not certification of new behaviours; ORD-005 and ORD-010 remain **uncertified**. |
| RISK-010 / ENG-017 | **RED**; the risk boundary is not enforced as required. |
| PRICE-003 / PRICE-008 | Existing **PASS** findings only. |
| Remaining RISK / PRICE rows | **BLOCKED** by quoted matrix boundaries/oracles. No new tests or passes are claimed from risk3/price3. |

This addendum records the provided review and integrated matrix dispositions; it does not expand test scope or claim full certification.

## 2026-12-08 addendum — R9/R10 c124 review

**Basis:** integration candidate `c124e82b405f9b08d723c702159e759f67a5253e`; comparison base `ad532a1fa36990deac6a70be7687d5ea76af2e36`. The following results are scoped to those revisions and are not a full certification.

| Probe / rule | Evidence at c124 vs base | Disposition |
|---|---|---|
| A1 `test_core_dex_scope_and_ui_truth.py` | Candidate `TOTAL=41 FAILED=0`; base `TOTAL=41 FAILED=20`. | **PASS now** (41/41); base had 20 failures. |
| `test_ui_restore_red.py` | Candidate and base pytest: 19 passed each. | **PASS** both revisions (19/19). |
| `test_script_suites.py` | Candidate pytest: 37 passed; base: 34 passed, 3 failed. | **PASS now** (37); baseline had 34+3 failures. |
| Pill browser `test_live_screen_pill_browser.py` | Candidate blocked: Node cannot resolve `playwright` (`Cannot find module 'playwright'`). | **ENV-BLOCKED**; no behavioral verdict. |
| M6 scenario within `test_core_missed_entry_rule.py` | Candidate script `TOTAL=89 FAILED=2`. M6 `M6_CYCLE_SKIPS_CLOSED_ENTRY_WITH_A_DIFF` reports handled `['m40','m41']`, rows `[]`. Core cycle line 12858 and row writer lines 11808–11824 identify the candidate path; candidate fails to record required terminal diff. The second failure is M7. Base crashes earlier at Core:6791 (`NoneType.sleeve`), so it is not a valid behavioral comparison. | **Candidate regression / FAIL**, not a pass. |
| `test_core_send_off_exit_owed_restart.py` | Candidate pytest fails at line 49: actual owed `0.5`, expected `0.2`; base file absent. | **FAIL**. |
| Reservation release/lifecycle | Candidate pytest: release 2 passed; lifecycle 13 passed. Direct-script runs were silent and are not counted. Base files absent. | **Candidate-only pytest green**, no baseline comparison. |

### Production hunk-to-rule map (R10)

Map covers the changed Core hunk groups and remaining runtime production files in the review scope. Named rule labels are as recorded in R10; this is not a certification verdict.

- `HL_Copy_App_SSOT.py` `_build_live_top_status` (1485): **UI state truth**.
- `exchange_truth.py` module wording / `reconcile_sleeve` deletion: **Converge-gone / no independent sleeve convergence**.
- Core line 17 design-contract comment deletion: **SERVES NO RULE** (comment only).
- Core `_follower_dex_names` (215, 225): **DEX-scope**.
- Core integrity severity/status (1093–1106, 2601–2625): **operator/integrity status truth**.
- Core `ManualLedger` close reservation/settlement, fill booking and ownership-breach paths (3955–4088): **Line-9 cap / reservation / held-close ownership safety**.
- Core `IntentBuilder` exit sizing (4660): **Converge-gone / no convergence exception**.
- Core close send lifecycle, retry/resting-age handling, no-ownership hold, order-status evidence, recovery/queue and sender lifecycle groups (5045–8098): **reservation / held-close / Line-9 cap**.
- Core close intent/wire planning/capping/held resend (6777–6916), `_sleeve_now` (6981), `SenderGateway` switch-off paths (7418, 7473, 7489): **Line-9 ownership cap / held-close**.
- Core `CopyFillMatcher` (9845, 10047, 10542): **Line-9 ownership accounting / reservation settlement**.
- Core `ServiceStateWriter` (10861): **operator/UI state truth**.
- Core cycle/replay/late-closed handling (11048–11359, 11809–11997, 12796, 12846–12943): **late-entry/cycle diff audit and durable replay/dedupe**; removed convergence block is **Converge-gone**. The M6 failure specifically concerns cycle routing at 12858 and row writer 11808–11824.
- Core `run_self_test` (14136–14186): **SERVES NO RULE** (self-test expectation changes, not runtime behavior).
- Core `main` deletion (14972): **SERVES NO RULE** (removed entrypoint; convergence removal is separately mapped above).
- Deleted `HL_Live_Copy_Service.py` and `convergence_shadow.py`: **Converge-gone**.
- R10 reports no other unmapped runtime production files in the reviewed inventory; harness and certification/artifact tools are not runtime production.

### Historical and superseded dispositions

- `cf973b6f0c73977b5c4d336369bc14c1f55e0031` findings remain **historical/scoped PASS** only for held-close and ORD-002 criteria; they are not full-surface acceptance.
- `53c169940b4fe6613d4f12e377bb0a46bcb860e2` fail-open reservation findings at Core 5057–5058 and malformed-status handling at 6431–6433 are **superseded by the fixes present at c124** for those two points only. This does not supersede unrelated reds or confer a broad PASS.
- **Verdict at c124: RETURN** for the M6/M7 candidate reds and owed-restart failure. Browser pill remains environment-blocked; reservation suites are candidate-only evidence.


## 2026-12-08 addendum — lane returns, final-head ruling, and soak gate

**Documentation basis:** winning docs branch base `c1651df3618acbccfa3fc7e2a438c06d1144e55c`; lane reviews, final-head review, and soak-gate prep dated 2026-12-08. These are recorded dispositions, not new tests or certification.

### Lane verdicts — all RETURN

| Reviewed lane tip | Finding | Disposition |
|---|---|---|
| M6 `a89a23c4175f696956e856fa176098a782fffd8f` | Production delta is comment-only; executable behavior is unchanged. The M6 cycle still FAILS: no `MISSED_ENTRY_LEADER_ALREADY_CLOSED` row for m39; Core cycle at 12858 and row writer at 11808–11824. | **RETURN** — production repair absent and named assertion unmet. |
| Send-off restart `49c91f2b0bff7389777e2dfc50de672b3eb2b8c0` | Test-only fixture/expectation change: sleeve 0.5→0.8 and drain 0.3→0.6. Production defect unchanged; owed amount remains 0.5 vs expected 0.2. | **RETURN** — revised fixture does not fix production. |
| H3 on/off `bbd337631986bdf31b1a314e4179088699c20150` | ENTRY send ON/OFF test only; no production change. Owed/held EXIT under OFF remains failing at 0.5 vs 0.2. | **RETURN** — test does not cover/fix the failing EXIT behavior. |

### Final head `c124e82b` — RETURN under governing tolerance ruling

Basis: reviewed head `c124e82b405f9b08d723c702159e759f67a5253e` against `ad532a1fa36990deac6a70be7687d5ea76af2e36`. Core is net +94 lines versus the base. Converge production code is gone/deleted; no convergence/mop-up path is claimed. This does not confer a broad PASS.

**Governing coordinator tolerance ruling (applied as supplied):** enforce `max_close_adverse_diff_pct` on close branches; when adverse close difference is within tolerance, the close proceeds; outside tolerance, a close still in profit must send, otherwise use a resting LIMIT at the leader price and alert. Preserve the `pre_enable` cutoff from `enabled_at`, with engine-start fallback when no explicit enable time exists. Enforce the sleeve cap. Converge remains deleted (no convergence/mop-up production path). The `ops/BOSS_RULES_CHECKLIST.md` file is absent at the reviewed head, so it is not represented as present evidence; the supplied coordinator ruling governs.

RETURN gaps: Core 7746–7753 is alert-only and lacks the profit-vs-loss branch and resting-limit branch required by the ruling. Missing tests include close profit split, leader-close resting-resolution, periodic alert when leader never closes, and `pre_enable` `enabled_at`/fallback. The final-head review also reports two missed-entry script failures with no baseline comparison; do not treat them as established new regressions or as a pass. The three lane RETURNs above retain their own exact findings.

### Soak gate — NOT MET; deploy withheld

- `trading_stack/_tools/soak_check.py:26` is pinned to prefix `ad532a1f`; the soak check therefore does not establish green/reviewed status for a different candidate.
- The launcher is idempotent and does not back up files or stop/restart an already-running engine. Invocation alone is not a replacement deploy procedure.
- Live Core PID 48712 was observed; repository HEAD was `ad532a1fa36990deac6a70be7687d5ea76af2e36`, and the on-disk Core blob matched that HEAD. The running process's loaded SHA and cwd were not independently proven. Do not equate disk/blob identity with loaded-code identity.
- Required green-and-reviewed candidate gate is not established. Deployment is withheld pending that gate and an authorized backup/stop/restart and identity verification procedure.

### Cross-references unchanged

ENG-011 engine-red and RISK-010 `max_diff_pct` unenforced remain as previously recorded; this addendum does not alter those rows or their status.
