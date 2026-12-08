# Gate scoreboard on integ/fixbatch-20261208 f43e80b9 (round 3)
Overlay order: baseline-triage-717, baseline-triage, send-rows, close-rows, ownership-rows, triage-c, triage-b (triage-b last).
Parallel run (6 workers): 173 of 195 exit 0, 22 non-zero. Sequential rerun of the 22: 1 passes (test_post_start_close_not_silent, parallel-run state interference), 21 still non-zero.

## test_close_held_no_ownership.py
- failing checks: NO_OWNERSHIP_CLOSE_IS_HELD, HELD_CLOSE_NOT_HELD_TWICE

## test_close_ioc_retry_mid_fallback_red.py
- failing checks: MISSING_ALL_MIDS_BOUNDED_CRITICAL_THEN_REST

## test_close_through_book_escalate_red.py
- failing checks: AGED_STANDING_CLOSE_SENDS_NOTHING_SWITCH_OFF

## test_core_add_hold_pending_close.py
- failing checks: none listed
- last error: AssertionError: False != True

## test_core_close_to_target.py
- failing checks: none listed
- last error: AttributeError: 'types.SimpleNamespace' object has no attribute '_floor_wire_size'

## test_core_dex_scope_and_ui_truth.py
- failing checks: S5_NEW_LEADER_MARKET_RESOLVES_ON_FIRST_TRADE, S6_HELD_DEX_JOINS_SCOPE, S6_HELD_DEX_NOW_IN_EXPOSURE_CAPS, S6_NEXT_SWEEP_SKIPS_IT

## test_core_disk_full.py
- failing checks: D4D_RUN_CYCLE_REPORTS_STATE_FAILURE_THROUGH_PUBLIC_INTERFACE

## test_core_follower_dex_exists.py
- failing checks: UNKNOWN_FAILS_CLOSED_NO_FALLBACK, EMPTY_ANSWER_IS_UNKNOWN, TEST_FETCHER_SKIPS_LOOKUP

## test_core_network_and_global_controls.py
- failing checks: G12_CROSS_NETWORK_LIMIT_FROM_FOLLOWER_MID_UNITS_KEPT, G13_CLOSE_DIFF_ALERT_DOES_NOT_BLOCK_CLOSE, G13_CLOSE_WITHIN_DIFF_SENT_REDUCE_ONLY, G13_ZERO_CLOSE_DIFF_IS_OFF, R3_EXIT_PRICED_FROM_OWN_POSITION_WHEN_NO_MID, R3_EXIT_WITH_NO_PRICE_AT_ALL_IS_SENT_AT_LEADER_PRICE, F1_SAME_NETWORK_ENTRY_PRICED_FROM_FRESH_MID_NOT_LEADER_PRICE, F1_PRICE_MOVED_TOO_FAR_IS_NOT_CHASED, F4_SAME_NETWORK_EXIT_UNCHANGED_LEADER_PRICE

## test_core_run3_fixes.py
- failing checks: S2_FRESH_ENTRY_INSIDE_TOLERANCE_TAKEN, S2_LATE_ENTRY_45S_WITHIN_TOLERANCE_EXECUTES_AT_ONCE, S2_LATE_ENTRY_3600S_WITHIN_TOLERANCE_EXECUTES_AT_ONCE, S2_BEYOND_TOLERANCE_RESTS_AT_LEADER_PRICE, N2_SINGLE_LEADER_CLOSE_STAYS_REDUCE_ONLY, N3_RECORDS_DISAGREE_STAYS_REDUCE_ONLY, N5_PARTIAL_CLOSE_INSIDE_THE_NET_REDUCE_ONLY, N9_UNREADABLE_NET_SENDS_OWNED_SIZE_NOT_REDUCE_ONLY_ONCE, N9_NO_CATCH_UP_NO_BLIND_RESEND
- last error: RuntimeError: MASTER_REAL_ORDERS_OFF

## test_core_run5_converge.py
- failing checks: none listed
- last error: AttributeError: 'LiveCopyCore' object has no attribute 'converge_once'

## test_core_slot_reservation_pacing.py
- failing checks: none listed
- last error: AssertionError: Lists differ: [AttributeError("'RecordingSenderGateway' [2321 chars]g'")] != []

## test_core_stale_snapshot_replay.py
- failing checks: STALE_FILL_HAS_EXACTLY_ONE_REAL_TERMINAL, NO_FILL_LEFT_WITH_ZERO_TERMINAL_ROWS

## test_core_standing_close_guard.py
- failing checks: LAG_SIZES_FROM_OWNED_NOT_EXCHANGE, LAG_NOTHING_TO_CLOSE_SKIPS, LAG_FULL_POSITION_KEEPS_ORDER_SIZE, LAG_WALLET_CLOSE_ONLY_IS_NOT_REDUCE_ONLY

## test_core_switch_states.py
- failing checks: S10_UI_READS_SEND_MODE

## test_leader_ownership_invariant.py
- failing checks: none listed
- last error: AssertionError: False is not true : {'copy_fill_id': 'impossible', 'wallet_position_before': -1.0, 'wallet_position_after': -2.0, 'coin_

## test_live_screen_truth.py
- failing checks: L3_PILL_FOLLOWS_MASTER_SWITCH

## test_ownership_alarm_instant.py
- failing checks: ALARM_RECORDED_IN_LEDGER_FOR_A, ALERT_ROW_APPENDED_INSTANTLY_FOR_A, ALARM_RECORDED_IN_LEDGER_FOR_B, ALERT_ROW_APPENDED_INSTANTLY_FOR_B, BANNER_RED_AND_NAMES_THE_BREACH_AFTER_IMPOSSIBLE_BOOKING

## test_pending_close_balance.py
- failing checks: T6_SLEEVE_CAP_NEVER_EXCEEDED

## test_screen_run4.py
- failing checks: S1_SENDING_OFF_WHEN_SWITCH_OFF, S1_ONE_LABEL_ON_SCREEN, S12_BANNER_FACTS

## test_standing_guard_resend_20261208.py
- failing checks: SG_RESEND_01
