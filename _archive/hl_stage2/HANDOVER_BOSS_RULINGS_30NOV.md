# Handover: Boss rulings on close rules (30 Nov 2026), branch fix/boss-rulings-close-rules

Base: 22a19905. Rules source: ops/BOSS_RULES_CHECKLIST.md. Line 9 (18 Nov 13:10Z, "WE COPY THE LEADER") is the close-sizing
rule. Line numbers below count the bullets under "Closes and trading invariants".

## Boss overrides (newest first)
- 30 Nov 12:50Z, FINAL. Boss: "if we change the amount to suit our individual exchange account versus what the leader ratio
  is telling us to do, then we fuck another sleeve for another account. If the status of other accounts means that our account
  should be at -2, then that is exactly what the fuck should happen." Ruling: a close sends the OWNED sleeve size, not adjusted
  to our own sleeve (Boss 2026-12-07: sleeve cap only, supersedes the exchange-net wording), not reduce-only, unless the exchange itself requires reduce-only (line 9). Applies to every close path:
  main, sole sleeve, mismatch, held re-send, and exit-recovery remainder.
  Governance text this overrides (all in the project folder):
  * source-docs/local-trading/Hyperliquid scanner/LIVE WALLET TRADING/BUILD_CONTRACT.md
    - invariant 2: "Every coin has exactly one account-level target (desired_position)."
    - invariant 3: "Leader fills are triggers only; they do not dictate follower order size."
    - invariant 12: "Unknown/unclassified/stale state is fail-closed."
  * source-docs/local-trading/Hyperliquid scanner/LIVE WALLET TRADING/FAILURES.md
    - ARCH-008 (architectural_mistake): prevention "All order sizing, reduce_only, min-notional, margin, and open-order checks
      use account-net state."
    - LOGIC-006 (logic_loop): prevention "Every coin has exactly one account-level target; sleeves may explain attribution but
      cannot size orders."
    - EXC-002 (exception_rule, actual_position_unknown): "No exchange order. Fail closed." Applies to a close with an unreadable
      net only as far as line 9 allows: re-read once, then the owned size, not reduce-only.
    - EXC-007 (exception_rule, reduce_could_flip): "Block unless reduce_only true, size <= actual reducible account-net
      exposure, and post-fill cannot flip." Overridden for closes (no reduce-only, no net cap, flips allowed).
  * Also in source-docs/hyperliquid-build4/FAILURES.md and GUT_CONTRACT.md (cited as the same rules; not individually checked).
- 30 Nov 12:38Z: (2) a close may cross zero; (4) a ledger/exchange mismatch only alerts; (3) a missing follower price falls back
  to the leader fill price, no time limit; (1),(5),(6),(7) ratified.
- 30 Nov 12:57Z (coordinator, Boss's ruling applied consistently): the exit-recovery remainder follows the same rule.

## Reviewer fix (6c3fae14 review)
- `OwedCloseQueue.add(held=True)` on an existing entry now sets `held: true` on that entry. Red test H7 in test_close_held_no_ownership.py.

## What the code does now (HL_Live_Copy_Service_Core.py)
- Main close path (`_close_wire_plan`): owned size, not reduce-only, not clamped to the exchange net. Readable flat net sends
  nothing. Unreadable net: re-read once, then the owned size, not reduce-only. Dust and CLOSE-only-off paths unchanged.
- Exit-recovery remainder (`ledger_may_lag=True`): owned size (the remainder), not reduce-only, not clamped; no min-notional
  trim. A readable flat net sends nothing.
- Ledger/exchange mismatch: alerts and logs (`close_ledger_exchange_mismatch`) for any mismatch; the send is unchanged.
- No ownership record (line 9): the ownership gate sends nothing, alerts (`close_held_no_ownership`), and HOLDS the close in
  the owed queue (persisted, once per intent, `held: true`). The held close is re-sent with the next owned close for the same
  leader, coin and side, capped at the owned sleeve, not reduce-only, settled by the filled size.
- Owed queue: no excess writer any more (`_owe_close_excess` has no callers; left in place to delete after review).
- `_sole_sleeve_on_coin` has no callers now (line 18 cap removed by the 12:50Z ruling); left in place.
- Missing follower price for a close: the leader fill price is the fallback (item 3). Unchanged.

## Checklist lines and what satisfies each
- Line 9 "Closes are not reduce-only except ... A close sends the fill-proven owned size, not clamped to the exchange net":
  main path and exit-recovery remainder.
- Line 9 "Unreadable net: re-read once, then the owned size, not reduce-only": unchanged.
- Line 9 "Readable flat net: send nothing": unchanged.
- Line 9 "No ownership record: send nothing and alert": gate + `close_held_no_ownership`.
- Line 9 "A held close is re-sent by the owed-close queue once ownership appears": `_held_resend`. Timing: it rides with the
  next owned close, not as a separate order (deviation 1).
- Line 18 "close the whole asset position if we own no other sleeve": OVERRIDDEN by Boss 30 Nov 12:50Z. Not implemented.
- Ruling 12:38Z (2) cross zero, (4) mismatch alerts: done.

## Held-close interpretation of line 9 (Boss 30 Nov 13:15Z, final)
- Boss: "A close is a fill to me." Nothing should prevent a close from going out. The held re-send stays as line 9 is written.
- Ruling: NO fill-lag window, NO drop-on-reopen. A held close (no ownership record when it arrived) is re-sent with the next
  owned close for the same leader, coin and side, capped at the owned sleeve, once ownership appears. If our sleeve reopens
  later, the held close still goes out on that reopened sleeve. Boss accepts the reopen case.
- Pinned by test_held_stale_and_flat.py: HELD_CLOSE_RESENT_ON_REOPEN_PER_LINE_9 (owned 0.5 + held 0.5 -> 1.0 total, capped at
  the sleeve). FLAT_SLEEVE_CLEARS_HELD_AMOUNT (a flat sleeve clears the held amount).
- Known risk Boss accepts: a held close can land on a later position of the same leader.

## Deviations for Boss to ratify
1. A held close is re-sent with the NEXT owned close for that leader and coin, not as its own order when ownership appears.
2. The held amount is capped at the owned sleeve (never more than we own).

## Test expectations changed (old expectation -> rule that replaces it)
Old expectations encoded the reduce-only clamp to the readable net and the line 18 sole-sleeve cap. Each change is justified
by the rule named.
- test_core_close_to_target.py (36). Old: a close above the readable net sent the net part reduce-only, e.g. ABOVE_NET
  (10 owned, 4 net) -> (True, 4.0). New: owned, not reduce-only, (False, 10.0). Replaced by line 9 + Boss 12:50Z. Same for
  CLOSE_ABOVE_NET, WALLET/HEADER CLOSE-ONLY above-net, NO_TRIM, NO_MIN_CHECK, OVERSIZED (old (True,8.0) -> (False,12.0)),
  LINE9_ABOVE_NET_EDGE, NET10_OWNED12 (old (True,10.0) + owed 2 -> (False,12.0), owed none), SHORT_SIDE_MIRROR (old (True,10.0)
  + owed -> (False,12.0), owed none), LEDGER_MAY_LAG (old (True,10) reduce-only fallback -> (False,10), Boss 12:50Z).
  Unchanged: DUST, SWITCH-OFF, READABLE_FLAT (sends nothing), UNREADABLE (owned, not reduce-only), NET10_OWNED4
  (old (True,4.0) -> (False,4.0)).
- test_core_owed_excess.py (19). Old: SOLE_10_12 sent 10 reduce-only and owed 2; SHORT_MIRROR_SOLE sent 10 reduce-only. New:
  12 not reduce-only; the exchange ends at -2 (short mirror at +2); no owed. Replaced by Boss 12:50Z. MISMATCH_SHARED: old
  (True,10.0) reduce-only, exchange ends flat -> new (False,12.0), exchange ends at -2. Replaced by Boss 12:38Z ruling (4).
- test_core_standing_close_guard.py (23). Old: LAG_SIZES_FROM_EXCHANGE_ONLY (6 owned, 4 net) -> (True,4.0); LAG_NOTHING_TO_CLOSE
  for a short exchange (-3) -> size 0; LAG_FULL_POSITION_KEEPS_ORDER_SIZE and LAG_WALLET_CLOSE_ONLY -> (True,6.0). New: owned
  size (False,6.0) in each; only a flat net sends nothing. Replaced by line 9 + Boss 12:50Z (exit-recovery remainder follows
  the same rule, ruling 12:57Z).
- test_core_c01_close_no_mid.py (5). Old: closes asserted reduce_only True. New: False. Replaced by line 9.
- test_close_missing_follower_mid.py (4). Old: reduce_only True. New: False. Replaced by line 9. Price fallback check
  unchanged (item 3).
- test_core_owed_close_queue.py (17 -> 6). Eleven checks removed. Each one tested excess creation or the drain of the excess
  writer, which the rulings removed (Boss 12:50Z: no net part, no excess). Old expectation -> what replaces it:
  * FIRST_CLOSE_SENDS_NET_PART_REDUCE_ONLY: (True, 10.0) -> no net part; owned size, not reduce-only (Boss 12:50Z).
  * EXCESS_IS_QUEUED: owed 2.0 queued -> no excess is queued (Boss 12:50Z).
  * NEXT_CLOSE_RESENDS_OWED_UP_TO_NET: owed 2.0 drained up to the readable net (5.0 reduce-only) -> held closes are re-sent
    capped at the OWNED sleeve, not the net (line 9 held-close rule; Boss 12:50Z removes the net cap).
  * OWED_STAYS_UNTIL_SETTLED: owed stays 2.0 -> not applicable, no excess. Settling a held close is covered by H4 in
    test_close_held_no_ownership.py.
  * SETTLED_DRAIN_CLEARS_OWED: drain clears owed -> covered by H4 (held settled by fill).
  * DRAIN_NEVER_PASSES_READABLE_NET: drain 1.0 capped at net 10 -> replaced by the owned-sleeve cap (H5, line 9 held rule).
  * FLAT_CLEARS_OWED: flat clears the excess -> covered for held entries by H8 (exchange flat clears the held entry).
  * RESTART_KEEPS_AND_DRAINS_OWED: restart keeps excess and drains it -> persistence is still tested (QUEUE_PERSISTS_ACROSS_RESTART);
    the drain on restart is replaced by the held re-send (H3-H5). Not separately re-tested after restart. Gap.
  * STALE_OWED_IS_NOT_DRAINED_ON_REOPENED_POSITION: a stale excess is not drained on a reopened sleeve -> NOT COVERED. The
    sleeve_after identity check was in the excess drain only; held closes have no sleeve identity. Gap, to be decided.
  * FLAT_SLEEVE_CLEARS_OWED: sleeve flat clears owed -> NOT COVERED (the sleeve-flat branch). Gap.
  * SETTLE_BY_FILLED_ONLY_LEAVES_UNFILLED_OWED: settle by filled size -> replaced by H4 for held closes (`_settle_owed_drain`
    is unchanged). Partial fill is not re-tested. Gap.
  Kept (class-level, unchanged behaviour): ADD_SAME_INTENT_IS_NOT_DOUBLED, OPPOSITE_SIDE_IS_REFUSED,
  QUEUE_PERSISTS_ACROSS_RESTART, SETTLE_REDUCES_OWED, SETTLE_TO_ZERO_CLEARS_ENTRY, STUCK_ALERT_FIRES_ONCE.
- test_core_owed_excess.py (19). Pinned the -2 flip. Old -> new, with the rule that replaces each:
  * SOLE_10_12_SENDS_NET_PART_REDUCE_ONLY (True, 10.0) + owed 2 + repair -> SOLE_10_12_SENDS_OWNED_12_NOT_REDUCE_ONLY (False,
    12.0); exchange ends at -2 (EXCHANGE_ENDS_AT_MINUS_2); no owed (WRITES_NO_OWED). Replaced by Boss 12:50Z: a close that
    takes the account past flat is correct.
  * SHORT_MIRROR_SOLE (True, 10.0) reduce-only, exchange flat -> (False, 12.0), exchange ends at +2. Boss 12:50Z.
  * MISMATCH_SHARED (True, 10.0) reduce-only, exchange flat -> (False, 12.0), exchange ends at -2. Boss 12:38Z ruling (4).
  * Unchanged: SOLE_10_4 (owned 4 below net 10), SHARED_SENDS_OWNED (owned 12 not reduce-only), flat net sends nothing,
    converge residual, same-side mismatch logged.
- New tests: test_close_boss_rulings.py (8), test_close_held_no_ownership.py (11, incl. H7 legacy-entry fix and H8 flat clear), test_close_lag_no_clamp.py (5),
  test_close_missing_follower_mid.py (4). Red before the change.

## Open items
- Owed entries persisted before this change (excess) are never drained again; they still raise the stuck alert.
- Gaps listed above (sleeve-flat clear, stale-drain identity, restart drain, partial-fill settle) are not covered by tests.
- Removed-but-kept helpers: `_owe_close_excess`, `_sole_sleeve_on_coin`. Delete after review.
