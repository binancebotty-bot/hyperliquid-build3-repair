# Gate scoreboard: tests/gate-20261208 @ 123be48f (serial, no -I, HL_LIVE_ENV_FILE=/nonexistent, 150s each)
Files: 194; exit 0: 183; non-zero: 11.

## test_close_ioc_retry_mid_fallback_red.py (exit 1)
- failing checks: MISSING_ALL_MIDS_BOUNDED_CRITICAL_THEN_REST

## test_close_through_book_escalate_red.py (exit 1)
- failing checks: AGED_STANDING_CLOSE_SENDS_NOTHING_SWITCH_OFF

## test_core_add_hold_pending_close.py (exit 1)
- failing checks: none listed
- last error: AssertionError: False != True

## test_core_dex_scope_and_ui_truth.py (exit 1)
- failing checks: S5_NEW_LEADER_MARKET_RESOLVES_ON_FIRST_TRADE

## test_core_follower_dex_exists.py (exit 1)
- failing checks: UNKNOWN_FAILS_CLOSED_NO_FALLBACK, EMPTY_ANSWER_IS_UNKNOWN, TEST_FETCHER_SKIPS_LOOKUP

## test_late_closed_persist.py (exit 1)
- failing checks: pre-enable late fill writes no row

## test_live_screen_truth.py (exit 1)
- failing checks: L3_PILL_FOLLOWS_MASTER_SWITCH

## test_ownership_alarm_instant.py (exit 1)
- failing checks: ALARM_RECORDED_IN_LEDGER_FOR_A, ALERT_ROW_APPENDED_INSTANTLY_FOR_A, ALARM_RECORDED_IN_LEDGER_FOR_B, ALERT_ROW_APPENDED_INSTANTLY_FOR_B, BANNER_RED_AND_NAMES_THE_BREACH_AFTER_IMPOSSIBLE_BOOKING

## test_pre_start_batch_silent.py (exit 1)
- failing checks: pre-start batch writes no rows

## test_screen_run4.py (exit 1)
- failing checks: S1_SENDING_OFF_WHEN_SWITCH_OFF, S1_ONE_LABEL_ON_SCREEN, S12_BANNER_FACTS

## test_send_switch_rows_20261208.py (exit 1)
- failing checks: none listed
- last error: AssertionError: True is not false : EXIT label forces reduce_only; checklist line 9 says closes are never reduce-only by intent
