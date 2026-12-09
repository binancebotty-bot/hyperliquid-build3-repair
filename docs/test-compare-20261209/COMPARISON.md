# Test comparison, 2026-12-09: test_core_disk_full and test_release_through_real_gate

Method: fresh detached worktrees (no untracked state), headless, `python <file>` from worktree root, one process per file, same runner for every ref. Logs sanitised (home path replaced with `<home>`). Raw logs in `logs/`.

## Refs

| ref | commit | role |
|---|---|---|
| f8a3e117 | f8a3e117b95d82fafaad6fcfd33cfa8846f7cd65 | candidate (integ/deploy-candidate-20261209) |
| b6e4aee4 | b6e4aee4 (HEARTBEAT-FIX-B) | parent of candidate |
| 6c46ab9c | 6c46ab9c | nearest integ base in candidate ancestry |
| f8cbde09 | f8cbde09 | intermediate (52ee632a..b6e4aee4 range) |
| 52ee632a | 52ee632a | intermediate, parent of b6e4aee4 |
| d108a435 | d108a435 | earlier deployed base (from prior run) |

## Results

| file | f8a3e117 | b6e4aee4 | 6c46ab9c | f8cbde09 | 52ee632a | d108a435 |
|---|---|---|---|---|---|---|
| test_core_disk_full | FAIL (D4D, 28/29) | FAIL (D4D, 28/29) | PASS (29/29) | PASS (29/29) | PASS (29/29) | PASS (29/29) |
| test_release_through_real_gate | FAIL (3/8: E1, E6, E7) | FAIL (3/8: E1, E6, E7) | FAIL (3/8: E1, E6, E7) | not run | not run | not present |

D4D failure text (candidate and b6e4aee4): `D4D_RUN_CYCLE_REPORTS_STATE_FAILURE_THROUGH_PUBLIC_INTERFACE: run_cycle raised None; reported=['AttributeError', 'OSError']`.

## Findings

1. **test_core_disk_full regression is introduced by b6e4aee4.** 52ee632a and f8cbde09 pass 29/29. b6e4aee4 (HEARTBEAT-FIX-B) fails D4D, and the candidate inherits it. The disk-full errors are simulated by the test; host disk space is not the cause (C: has about 79 GB free). This is a real regression at the candidate.

2. **test_release_through_real_gate: where it first appears.** Added in `338771c4` (2026-12-08, "startup release sweep through the REAL send gate with recording mock exchange (8/8)"). Modified in `61f4d806` ("release e2e mock reports totalSz"). `338771c4` is an ancestor of 6c46ab9c, b6e4aee4 and f8a3e117. It is NOT an ancestor of d108a435, so the file is absent there. That explains the missing baseline at d108a435.

3. **Pre-existing claim, with proof.** test_release_through_real_gate already fails at 6c46ab9c (3/8, same checks E1, E6, E7 as the candidate). It is therefore pre-existing at the integration base 6c46ab9c, not introduced by the candidate. Its absence at d108a435 is because d108a435 predates the test, not because the test is environmental.

4. **Not an environmental cause.** Both failing files reproduce on fresh checkouts at multiple refs with the same runner.

## Earlier results carried forward (from the prior run)

- test_c18_429_no_pause: FAIL on f8a3e117 and d108a435 (pre-existing at d108a435).
- test_core_crash_loss_persist_before_ack: FAIL on f8a3e117 and d108a435 (pre-existing at d108a435).
- test_notional_unreadable_alert_red: PASS on fresh checkout. The earlier failure was stale untracked state in an old scratch worktree.

Nothing was pushed to main. No code was edited. Core was not changed.
