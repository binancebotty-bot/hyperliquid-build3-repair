# Lane results (19:02 UTC, 2026-12-09)

| Lane | Branch | Remote SHA | Raw test line at clean HEAD | Status | PID |
|---|---|---|---|---|---|
| alert-liq-lock | test/inv-alert-liq-lock-20261209 | 5ef6e5cf (pushed 19:00) | test_inv_launcher_lock 2 passed; test_inv_liquidity_gate 3 passed; test_engine_watchdog 48 passed; test_run_watchdog_delivery 8 passed. All exit 0 | PASS-CANDIDATE, awaiting Reviewer B | 40756 (alive) |
| baseline-reds-2 | fix/baseline-reds-2-20261209 | c8d20199 | 14 passed (prior) | exited without push; relaunched 19:02 | 19:02 relaunch |
| disk-alert | alert/disk-space-monitor-20261209 | 371b1611 | test_disk_space_alert.py 7 passed; test_hl_monitor_disk_space.py missing at clean HEAD (exit 4) | exited without push; relaunched 19:02 | 19:02 relaunch |
| gap-health (OpenCode HEALTH) | test/gap-health-20261209 | 377730a8 (pushed 19:05) | HEALTH-001 fixed: 8 passed. HEALTH-002 still FAILING, unchanged assertion (`test_gap_health.py:331`, COPY_POLL_STALE must block sizing) | HEALTH-001 corrected test pushed; HEALTH-002 held per controller, uncommitted edit saved to scratchpad\lanes\salvage\gap-health.v17.uncommitted.diff | exited |
| pacing-owed | fix/pacing-owed-20261209 | c1c2404a | 13 + 2 + 26 + 5 passed (prior) | lane alive, rework adds quoted-field, UTF-8 and cloid cases | 6980 (alive) |
| seed-b | fix/seed-b-20261209 | 795e92d0 (pushed 19:00) | test_pre_enable_uses_enabled_at 1 passed; test_seed_cutoff_contract 13 passed; test_seed_b_20261209.py as script: `RESULT::PROCESS_CRASH_RESTART_USES_DURABLE_CUTOFF_PASS`, `TOTAL=15 FAILED=0`, exit 0 | awaiting Reviewer B | exited |
| settle | test/gap-settle-20261209 | 3135252a | 13 + 2 + 9 passed | awaiting Reviewer B | exited |
| wallet | test/gap-wallet-20261209 | 46f2471f (pushed 19:00) | certification/test_wallet_restart_critical.py 1 failed, 4 passed, exit 1. Failing: test_UI_WALLET_013 (`:100`), `'LIVE' == 'OFF'` | Likely real fault: `_archive/hl_stage2/HL_Copy_App_SSOT.py:981-1003` returns service_eligible True for an account wallet configured LIVE+enabled (no account-wallet check). Caveat: exclusion could be enforced elsewhere; not ruled out | exited |
| builder-flip | test/inv-builder-flip-20261209 | none | no commit | exited without push; relaunched 19:02 | 19:02 relaunch |
| docs-reconcile | docs/gap-triage-reconciled-20261209 | 78b52938 | docs only, 46 rows unmapped | pushed | exited |
| gate-census | docs/gate-census-pinned-20261209 | ab073152 | docs only | pushed | exited |
| resting | fix/resting-leader-close-20261209 | 3fa672e2 | 14 of 14 script pass | pushed, review pending | - |
| ui-hide | fix/ui-hide-flatoff-20261209 | 28eb9fff | scripts 88 and 30 pass, FAILED=0 | pushed | - |

Notes:
- HEALTH-001 and HEALTH-002 verdicts from the lane: both tests were judged wrong. Core treats acknowledged userFills silence as normal until a 4 h default, and the cycle gate is alert-only by policy (HL_Live_Copy_Service_Core.py:13384). The lane's uncommitted edit changed HEALTH-002's expectation to allow entries, which contradicts its invariant "stale MASTER truth blocks sizing". Controller decision needed before any push.
- Scratch config: C:/Users/wigmore/lanes/_scratch_cfg/live_config.json, never written into a worktree.
