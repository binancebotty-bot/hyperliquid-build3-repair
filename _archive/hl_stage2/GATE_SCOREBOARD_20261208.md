# Gate scoreboard: tests/gate-20261208 @ 5d604a22 (serial run, no -I, HL_LIVE_ENV_FILE=/nonexistent, 150s each)
Files: 195; exit 0: 180; non-zero: 15.

## test_close_ioc_retry_mid_fallback_red.py (exit 1)
- failing checks: MISSING_ALL_MIDS_BOUNDED_CRITICAL_THEN_REST

## test_close_through_book_escalate_red.py (exit 1)
- failing checks: AGED_STANDING_CLOSE_SENDS_NOTHING_SWITCH_OFF

## test_core_add_hold_pending_close.py (exit 1)
- failing checks: none listed
- last error: AssertionError: False != True

## test_core_close_to_target.py (exit 1)
- failing checks: none listed
- last error: AttributeError: 'types.SimpleNamespace' object has no attribute '_floor_wire_size'

## test_core_dex_scope_and_ui_truth.py (exit 1)
- failing checks: S5_NEW_LEADER_MARKET_RESOLVES_ON_FIRST_TRADE, S6_HELD_DEX_JOINS_SCOPE, S6_HELD_DEX_NOW_IN_EXPOSURE_CAPS, S6_NEXT_SWEEP_SKIPS_IT

## test_core_follower_dex_exists.py (exit 1)
- failing checks: UNKNOWN_FAILS_CLOSED_NO_FALLBACK, EMPTY_ANSWER_IS_UNKNOWN, TEST_FETCHER_SKIPS_LOOKUP

## test_core_network_and_global_controls.py (exit 1)
- failing checks: G12_CROSS_NETWORK_LIMIT_FROM_FOLLOWER_MID_UNITS_KEPT, G13_CLOSE_DIFF_ALERT_DOES_NOT_BLOCK_CLOSE, G13_CLOSE_WITHIN_DIFF_SENT_REDUCE_ONLY, G13_ZERO_CLOSE_DIFF_IS_OFF, R3_EXIT_PRICED_FROM_OWN_POSITION_WHEN_NO_MID, R3_EXIT_WITH_NO_PRICE_AT_ALL_IS_SENT_AT_LEADER_PRICE, F1_SAME_NETWORK_ENTRY_PRICED_FROM_FRESH_MID_NOT_LEADER_PRICE, F1_PRICE_MOVED_TOO_FAR_IS_NOT_CHASED, F4_SAME_NETWORK_EXIT_UNCHANGED_LEADER_PRICE

## test_core_run3_fixes.py (exit 1)
- failing checks: S2_FRESH_ENTRY_INSIDE_TOLERANCE_TAKEN, S2_LATE_ENTRY_45S_WITHIN_TOLERANCE_EXECUTES_AT_ONCE, S2_LATE_ENTRY_3600S_WITHIN_TOLERANCE_EXECUTES_AT_ONCE, S2_BEYOND_TOLERANCE_RESTS_AT_LEADER_PRICE, N2_SINGLE_LEADER_CLOSE_STAYS_REDUCE_ONLY, N3_RECORDS_DISAGREE_STAYS_REDUCE_ONLY, N5_PARTIAL_CLOSE_INSIDE_THE_NET_REDUCE_ONLY, N9_UNREADABLE_NET_SENDS_OWNED_SIZE_NOT_REDUCE_ONLY_ONCE, N9_NO_CATCH_UP_NO_BLIND_RESEND
- last error: RuntimeError: MASTER_REAL_ORDERS_OFF

## test_core_run5_converge.py (exit 1)
- failing checks: none listed
- last error: AttributeError: 'LiveCopyCore' object has no attribute 'converge_once'

## test_late_closed_persist.py (exit 1)
- failing checks: none listed

## test_live_screen_truth.py (exit 1)
- failing checks: L3_PILL_FOLLOWS_MASTER_SWITCH

## test_ownership_alarm_instant.py (exit 1)
- failing checks: ALARM_RECORDED_IN_LEDGER_FOR_A, ALERT_ROW_APPENDED_INSTANTLY_FOR_A, ALARM_RECORDED_IN_LEDGER_FOR_B, ALERT_ROW_APPENDED_INSTANTLY_FOR_B, BANNER_RED_AND_NAMES_THE_BREACH_AFTER_IMPOSSIBLE_BOOKING

## test_pre_start_batch_silent.py (exit 1)
- failing checks: none listed

## test_screen_run4.py (exit 1)
- failing checks: S1_SENDING_OFF_WHEN_SWITCH_OFF, S1_ONE_LABEL_ON_SCREEN, S12_BANNER_FACTS

## test_send_switch_rows_20261208.py (exit 1)
- failing checks: none listed
- last error: AssertionError: True is not false : EXIT label forces reduce_only; checklist line 9 says closes are never reduce-only by intent
