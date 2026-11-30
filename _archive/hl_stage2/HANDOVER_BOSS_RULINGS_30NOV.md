# Handover: Boss rulings on close rules (30 Nov 2026), branch fix/boss-rulings-close-rules

Base: 22a19905. Rules source: ops/BOSS_RULES_CHECKLIST.md. Line 9 (18 Nov 13:10Z, "WE COPY THE LEADER") is the close-sizing
rule. Line numbers below count the bullets under "Closes and trading invariants".

## Boss overrides (newest first)
- 30 Nov 12:50Z, FINAL. Boss: "if we change the amount to suit our individual exchange account versus what the leader ratio
  is telling us to do, then we fuck another sleeve for another account. If the status of other accounts means that our account
  should be at -2, then that is exactly what the fuck should happen." Ruling: a close sends the OWNED sleeve size, not adjusted
  to our exchange net, not reduce-only, unless the exchange itself requires reduce-only (line 9). Applies to every close path:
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
  * Also in source-docs/hyperliquid-build4/FAILURES.md and GUT_CONTRACT.md (same rules; not individually checked).
- 30 Nov 12:38Z: (2) a close may cross zero; (4) a ledger/exchange mismatch only alerts; (3) a missing follower price falls back
  to the leader fill price, no time limit; (1),(5),(6),(7) ratified.
- 30 Nov 12:57Z (coordinator, Boss's ruling applied consistently): the exit-recovery remainder follows the same rule.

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
- test_core_owed_close_queue.py (17 -> 6). Removed: the engine-level excess/drain checks, which relied on the excess writer
  that Boss's rulings removed. Kept: class-level checks (persist, dedupe, settle, opposite side, stuck). Held-close behaviour is
  tested in test_close_held_no_ownership.py.
- New tests: test_close_boss_rulings.py (8), test_close_held_no_ownership.py (8), test_close_lag_no_clamp.py (5),
  test_close_missing_follower_mid.py (4). Red before the change.

## Open items
- Owed entries persisted before this change (excess) are never drained again; they still raise the stuck alert.
- Removed-but-kept helpers: `_owe_close_excess`, `_sole_sleeve_on_coin`. Delete after review.
