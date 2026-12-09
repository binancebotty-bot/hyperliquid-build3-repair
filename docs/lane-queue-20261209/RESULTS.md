# Lane results (18:40 UTC, 2026-12-09)

All Codex lanes had exited at 18:37. Three were relaunched at 18:40 on their existing briefs (alert-liq-lock, baseline-reds-2, seed-b), with HL_LIVE_CONFIG_FILE set to a scratch path.

| Lane | Branch | Remote SHA | Raw test line at clean HEAD | Status | PID |
|---|---|---|---|---|---|
| alert-liq-lock | test/inv-alert-liq-lock-20261209 | f3b34ca8 | `6 passed` (prior run, 3 files) | rework run exited with no push; relaunched 18:40 | 18:40 relaunch |
| baseline-reds-2 | fix/baseline-reds-2-20261209 | c8d20199 | `14 passed` (prior run, 3 files) | rework run exited with no push; relaunched 18:40 | 18:40 relaunch |
| disk-alert | alert/disk-space-monitor-20261209 | 371b1611 (pushed 18:40) | `test_disk_space_alert.py` 7 passed, exit 0. `test_hl_monitor_disk_space.py` exit 4, file not present at clean HEAD. FAILING-PARTIAL | pushed | exited |
| pacing-owed | fix/pacing-owed-20261209 | c1c2404a (pushed 18:40) | `test_close_reservation_lifecycle_20261208.py` 13 passed; `test_close_reservation_release_20261208.py` 2 passed; `test_core_order_pacing_owed_contract.py` 26 passed; `test_core_slot_reservation_pacing.py` 5 passed; all exit 0. `test_core_disk_full.py` exit 5, no pytest tests collected | pushed, not Reviewer-B re-reviewed | exited |
| settle | test/gap-settle-20261209 | 3135252a | `13 passed`, `2 passed`, `9 passed`, all exit 0 | pushed 17:43, awaiting Reviewer B re-review | exited |
| seed-b | fix/seed-b-20261209 | aa2bae46 | none new; rework run exited 18:23 with no push; relaunched 18:40 | relaunched | 18:40 relaunch |
| gap-health (OpenCode HEALTH) | test/gap-health-20261209 | e72a81f7 | `2 failed, 7 passed`, exit 1 | pushed, FAILING | exited |
| wallet | test/gap-wallet-20261209 | none | no commit | exited | exited |
| builder-flip | test/inv-builder-flip-20261209 | none | no commit | exited | exited |
| gate-census | docs/gate-census-pinned-20261209 | ab073152 | docs only | pushed | exited |
| docs-reconcile | docs/gap-triage-reconciled-20261209 | 78b52938 | docs only, 46 rows unmapped | pushed | exited |
| resting | fix/resting-leader-close-20261209 | 3fa672e2 | script `SUMMARY_14_OF_14_PASS` | pushed, review pending | no lane |
| ui-hide | fix/ui-hide-flatoff-20261209 | 28eb9fff | scripts `TOTAL=88`, `TOTAL=30`, FAILED=0 | pushed, no lane | no lane |

Notes:
- "Prior run" means the lane's last green line was recorded before its rework started.
- Rule: the Reviewer-B re-review is needed for pacing-owed, settle and seed-b. Reviewer-B items were in comments 7559287366 and 7559371983.
- Scratch config path: C:/Users/wigmore/lanes/_scratch_cfg/live_config.json, not written into any worktree.
