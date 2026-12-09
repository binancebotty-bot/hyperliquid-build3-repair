# Lane results (17:22 UTC, 2026-12-09)

| Lane | Branch | Remote SHA | Raw test line | Status | Live PID |
|---|---|---|---|---|---|
| alert-liq-lock | test/inv-alert-liq-lock-20261209 | f3b34ca8 | `6 passed in 5.20s` (clean HEAD, 3 changed test files, exit 0) | PASS-CANDIDATE (pushed 17:22; prior 605176a3 was `1 failed, 5 passed`) | 27816 |
| baseline-reds-2 | fix/baseline-reds-2-20261209 | c8d20199 | `14 passed in 3.23s` (clean HEAD, 3 changed test files, exit 0) | PASS-CANDIDATE (pushed 17:22; prior 5bb0c9d2 was exit 3) | 28464 (silent 18 min by log, not restarted) |
| pacing-owed | fix/pacing-owed-20261209 | 115e040d | `9 passed in 3.28s` (clean HEAD, changed files) | Reviewer B CHANGES_REQUIRED, rework in progress | 56588 |
| settle | test/gap-settle-20261209 | 3135252a | clean HEAD: `13 passed` (lifecycle_20261208), `2 passed` (release_20261208), `9 passed` (settle_restart_critical), all exit 0 | pushed 17:43; awaiting Reviewer B re-review | - (lane exited) |
| seed-b | fix/seed-b-20261209 | aa2bae46 | script runs `TOTAL=89/61/11 FAILED=0` (superseded, unverified by review) | Reviewer B CHANGES_REQUIRED, rework in progress | 56912 |
| ui-hide | fix/ui-hide-flatoff-20261209 | 28eb9fff | script runs `TOTAL=88 FAILED=0`, `TOTAL=30 FAILED=0` | scripts pass, no lane running | - |
| resting | fix/resting-leader-close-20261209 | 3fa672e2 | script `SUMMARY_14_OF_14_PASS` | scripts pass, no lane running; review pending | - |
| gate-census | docs/gate-census-pinned-20261209 | ab073152 | docs only, no test | pushed by controller from lane's prepared commit | - |
| docs-reconcile | docs/gap-triage-reconciled-20261209 | 78b52938 | docs only (GAP_TRIAGE.csv, reconciliation.md) | pushed by controller; 46 rows left unmapped | - |
| builder-flip | test/inv-builder-flip-20261209 | none | no commit | restarted once, index.lock denial earlier | 28344 |
| disk-alert | alert/disk-space-monitor-20261209 | 650753c3 | `3 passed in 0.05s` (clean HEAD, tests/test_hl_monitor_disk_space.py, exit 0) | PASS-CANDIDATE (pushed 17:22) | 50264 |
| wallet | test/gap-wallet-20261209 | none | no commit | running, silent 17:01 | 52028 |
| regression, engine, risk, lifecycle, order-network-pricing-health, settle gap | test/gap-*-20261209 | none | no commit | exited with no commit; relaunch with rows inlined, state unverified | - |
| CONTROL gap rows | test/gap-control-20261209 | none | not run (CONTROL rows excluded by instruction) | - | - |

Notes:
- "scripts pass" rows are standalone `__main__` scripts, not pytest tests. Run them as `python <file>`.
- Test lines at clean HEAD come from `git archive` exports under scratchpad\verify\clean.
- Reviewer B's CHANGES_REQUIRED for pacing-owed and settle is comment 7559287366; for seed-b it is 7559371983.
