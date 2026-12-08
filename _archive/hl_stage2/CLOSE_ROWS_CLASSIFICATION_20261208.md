# Close rows classification (tests/close-rows-20261208, base ad532a1f)
Judged against ops/BOSS_RULES_CHECKLIST.md line 9 and the 12-07 sleeve-cap ruling. No engine code changed.

## test_core_close_to_target.py (36 checks, 11 pass as written, 25 fail)
- Re-run with _sleeve_now stubbed to 1000 (not the 1.0 stub): 35 of 36 pass.
- So 24 failures are STALE STUB: the test stubs our sleeve at 1.0, so the 12-07 sleeve cap correctly clamps 10 to 1.0.
  Covers: AGREEING, CLOSE_ABOVE_NET, ABOVE_NET, PAST_TARGET, NEVER_CLOSES_MORE, WALLET/HEADER CLOSE_ONLY (4), UNREADABLE (3 rows), SWITCH_OFF, NO_TRIM, NO_MIN_CHECK, SHORT_SLEEVE, PURE_REDUCTION, OVERSIZED, SAME_SIDE, LINE9_* (2), NET10_* (3), SHORT_SIDE_MIRROR.
- REAL check remaining: LEDGER_MAY_LAG_SENDS_OWNED_NOT_REDUCE_ONLY returns (False, 0.0, "close rounds to nothing"). Cause not proven: _fill_proven_owned is unstubbed and reads LIVE_FILLS_CSV, so the result depends on the environment. Harness issue until shown otherwise.
- Reduce-only faults are NOT in this file (every reduce-only assertion passes at big sleeve), so the faults are in the netting helper and the first-send gates listed in the branch report.

## test_pending_close_balance.py
- T6_SLEEVE_CAP_NEVER_EXCEEDED: STALE EXPECTATION. Sleeve 0.05, three closes of 0.025. Cap holds at 0.05 (two lots reserved, third blocked). Test expects 0.075.
- Probe: sleeve 0.2, wire 0.1, held 0.15 -> merged 0.2 (sleeve-bounded). No oversell found in the merge.

## test_close_retry_consume_red.py: 2 of 3 fail (one consumer row per retry, got 0). Not yet traced; unclassified.
## test_core_standing_close_guard.py: 5 of 23 fail (REDUCE_ONLY_ROWS_ARE_LEFT_ALONE, LAG_*). Not yet traced; unclassified.

## Replay / escalation / sleeve cap (existing suites)
- test_close_through_book_escalate_red 18/18, test_core_exit_replay_restart 7/7, test_pending_close_cap_red 3/3, test_pending_close_cap_audit_red 3/3, test_replay_close_sleeve_cap OK, test_catchup_plan 11/11.
- Any-age replay: the 7-day clamp named in memory (HL_LIVE_POLL_MAX_CATCHUP_MS) is NOT in _archive/hl_stage2. Not verified where it lives; open.
- Concurrent closes: covered by T6 above and pending_close_cap tests. No oversell found.

## My tests (test_close_rows_behaviour_20261208.py)
- CR_RO_01 FAIL, CR_RO_03 FAIL: engine sets reduce-only by netting (fault, line 9).
- CR_RO_02, CR_RO_05 PASS.
- CR_RO_04: targets the netting-retry helper only; first-send unreadable path covered by close_to_target UNREADABLE (passes at big sleeve). Retarget pending.

## Update 10:55Z (round 2)
- LEDGER_MAY_LAG: PROVEN HARNESS. With _fill_proven_owned stubbed to 10, returns (False, 10.0, ""), matching the expectation.
- test_close_retry_consume_red: STALE FIXTURE SEAM. Retries are fed via send_attempt_recovery_rows, but the engine (since d8faea07) reads them from reconciliation.csv via iter_audit_history. With reconciliation=RETRIES all 3 pass.
- test_core_standing_close_guard: 4 LAG_* failures are the same unstubbed owned-size helper (harness). With it stubbed, they pass.
  REMAINING: REDUCE_ONLY_ROWS_ARE_LEFT_ALONE. Guard returns cancel (n=1) for an aged reduce-only standing row; test expects left alone. Test and guard contradict each other. NEEDS A RULING: should an aged reduce-only standing close be cancelled? Not called a fault.
- CR_RO_04: retargeted to _close_wire_plan (first send). PASS: unreadable net gives reduce-only False.
- CR_RO_01, CR_RO_03: FAIL, engine faults (netting sets reduce-only).

## Any-age replay (ad532a1f)
- test_core_missed_fills_any_age.py PASSES but proves nothing about the cap: it seeds the cursor at now-10d-2h, so the 10d-1h fill is after the cursor and no age cap applies. Its docstring "expected RED" is stale.
- test_core_missed_fill_10d_no_cursor_20261208.py (new): cursor cleared. ON ad532a1f the 10d-1h, 8d and 2d fills are NOT replayed (only the 1h fill is). A_ANY_AGE FAIL.
- Code: backstop start = cursor - overlap when a cursor exists (any age, no clamp); when cursor == 0 it is now - 24h - overlap (HL_LIVE_POLL_WINDOW_MS). The memory's HL_LIVE_POLL_MAX_CATCHUP_MS does NOT exist on ad532a1f (only mentioned in test docstring). A LEADER_HISTORY_GAP audit row is written for cursors older than 7d but does not replay.
- AMBIGUITY: test_core_missed_fills_any_age D_PRE_START says pre-start history is silent by design. A cursor-0 wallet may be intended as "new, silent". Needs a ruling: does a missing cursor after an outage count as "new" or as "missed"?
- Fix branches per coordinator: claude/missed-fills-replay-proof and claude/fix-c-stale-replay. Not checked out here.
