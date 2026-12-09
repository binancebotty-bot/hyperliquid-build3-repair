# Restart/soak task register (Claude coordinator, 2026-12-09 15:25Z, amended 15:27Z). Base: integ/deploy-candidate-20261209 = f8a3e117. No restart/deploy. State words kept separate: queued/started/pushed/reviewed/integrated.

| Task | Blocks restart? | Writer / reviewer-runner | State | Dep / ETA | Branch @ SHA | Receipt |
|---|---|---|---|---|---|---|
| Heartbeat (status refresh) | yes | Coder B / Reviewer B | pushed to staging ref only; staging push f8a3e117 is distinct from final integration; reviewed PASS | needs disk-full fix + full suite | integ/deploy-candidate-20261209 @ f8a3e117 (staging) | PR8 7555801057 |
| Disk-full regression (heartbeat seed guard) | yes | PC test worker / Reviewer B | pushed, static PASS; full 225-file run started | full-suite result | fix/heartbeat-b-stub-seed @ 93fd4a26 | PR8 7555754945, 7555801057 |
| Launcher interpreter pin + boot lock | yes | Hermes scratch / PC | started; scratch contention proof only (BOOT_LOCK_BOTH_SCOPES_PASS) | real launcher proof needed | none | PR8 7555322249 |
| Seed (start at now, any-age replay, bounded startup) | yes | PC writer (Codex headless) / Reviewer B | started 15:23Z | red tests + suites, ETA unknown | fix/seed-b-20261209 @ base f8a3e117 (no commit yet) | PC thread |
| UI hide only flat+off wallets | yes | replacement Coder A / Reviewer A | replacement Coder A started 15:00Z with source inspection; no new SHA yet; 28eb9fff superseded by CHANGES_REQUIRED (7554691360) | six red-first cases | task/ui-fix-A-review-20261209 @ 28eb9fff (old) | PR8 7554691360 |
| Pacing / order IDs / owed-close replay | yes | Coder A / Reviewer A | rejected twice, no candidate | durable-append contract, 5E19 | none | PR8 7553022777 |
| Resting-order lifecycle (verified leader close resolves resting order) | yes (lifecycle proof required before restart; not deferred) | PC writer / Reviewer B | pushed, narrowed; NOT re-reviewed; lock/crash-release/retry gaps open | HIGH3 items + re-review + lifecycle proof | fix/resting-leader-close-20261209 @ 3fa672e2 | PR8 7555968397 |
| Gate cleanup (95 delete rows) | yes (must finish BEFORE the next controlled testnet restart) | PC checker / Reviewer A | checked: 14 must KEEP, ~25 need human read; no deletion | pinned corrected census must pass Reviewer A | docs/gate-census-check-20261209 @ 4b297258 | PR8 7555863487 |
| test_release_through_real_gate (3/8 red) | yes (all-tests gate) | PC thread 'Diagnose three red baseline tests' (diagnose/fix) / Reviewer A | started 15:26Z; red since 6c46ab9c | diagnosis + fix | fix/baseline-reds-20261209 (no commit yet) | docs/test-compare fe6f42b |
| test_c18_429_no_pause, test_core_crash_loss_persist_before_ack | yes (all-tests gate) | PC thread 'Diagnose three red baseline tests' (diagnose/fix) / Reviewer A | started 15:26Z; pre-existing red on both builds | diagnosis + fix | fix/baseline-reds-20261209 (no commit yet) | docs/test-compare fe6f42b |
| Integration + health gate (every test_*.py, per-rule invariant table) | yes | PC test worker | runs only after all above are integrated; not started | all above integrated | none | none |

Soak starts only after every test and invariant passes (Boss rule).

Runnable now without shared writing: full-suite reruns on candidate branches, real-launcher proof in scratch, Reviewer re-reviews, gate census second read.
