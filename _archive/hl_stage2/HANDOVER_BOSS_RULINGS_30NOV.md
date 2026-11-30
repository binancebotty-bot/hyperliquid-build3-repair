# Handover: Boss rulings on close rules (30 Nov 2026), branch fix/boss-rulings-close-rules

Base: 22a19905. Rules source: ops/BOSS_RULES_CHECKLIST.md (line numbers count the bullets under "Closes and trading
invariants", first bullet = 1). Line 9 is the close-sizing rule (18 Nov 13:10Z, "WE COPY THE LEADER").

## Boss overrides (newest first)
- 30 Nov 12:50Z, FINAL: "if we change the amount to suit our individual exchange account versus what the leader ratio is
  telling us to do, then we fuck another sleeve for another account. If the status of other accounts means that our account
  should be at -2, then that is exactly what the fuck should happen." Ruling: a close sends the OWNED sleeve size, not adjusted
  to our exchange net. If that takes the account to -2, that is correct. No reduce-only or flip guard on closes.
  Supersedes the earlier close-sizing and fail-closed-for-closes rules named by the coordinator: BUILD_CONTRACT invariants 3
  and 12 (close sizing; fail-closed for closes), and FAILURES ARCH-008, LOGIC-006, EXC-002, EXC-007.
  NOTE: those documents are NOT in /mnt/project-files (searched by name and by ID on 30 Nov). Their text is cited here only as
  the coordinator named them. Please send the file paths so the overrides can be checked against the exact wording.
- 30 Nov 12:38Z: (2) a close may cross zero; (4) a ledger/exchange mismatch only alerts; (3) missing follower price falls back
  to the leader fill price, no time limit; (1),(5),(6),(7) ratified.
- 30 Nov 12:50Z, FINAL (above) also settles the line 18 question: a sole-sleeve close is NOT capped at the readable net.

## What the code does now (HL_Live_Copy_Service_Core.py)
- Close sizing (`_close_wire_plan`): the owned size, not reduce-only, not clamped to the exchange net. Readable flat net sends
  nothing. Unreadable net: re-read once, then the owned size, not reduce-only (line 9). Dust and CLOSE-only-off paths unchanged.
- Ledger/exchange mismatch: alerts and logs (`close_ledger_exchange_mismatch`) for any mismatch, same side or opposite. The
  send is unchanged (owned size, not reduce-only).
- No ownership record (line 9): the ownership gate sends nothing, alerts (`close_held_no_ownership`), and HOLDS the close in the
  owed queue (persisted, once per intent, `held: true`). The held close is re-sent when ownership appears: with the next owned
  close for the same leader, coin and side, capped at the owned sleeve, not reduce-only, settled by the filled size.
- Owed queue: no excess writer any more (`_owe_close_excess` has no callers; left in place to delete after review).
- Missing follower price for a close: the leader fill price is the fallback, no time limit (item 3). Unchanged.

## Checklist lines and what satisfies each
- Line 9 "not reduce-only except ... A close sends the fill-proven owned size, not clamped to the exchange net": main path.
- Line 9 "Unreadable net: re-read once, then the owned size, not reduce-only": unchanged.
- Line 9 "Readable flat net: send nothing": unchanged.
- Line 9 "No ownership record: send nothing and alert": gate + `close_held_no_ownership`.
- Line 9 "A held close is re-sent by the owed-close queue once ownership appears": `_held_resend`. Timing: it rides with the next
  owned close, not as a separate order at the moment ownership appears (deviation, see below).
- Line 18 "close the whole asset position if we own no other sleeve": OVERRIDDEN by Boss 30 Nov 12:50Z. Not implemented.
- Ruling 12:38Z (2) cross zero, (4) mismatch alerts: done.

## Deviations for Boss to ratify
1. A held close is re-sent with the NEXT owned close for that leader and coin, not as its own order at the moment ownership
   appears. Ownership usually appears on an entry, so the re-send waits for the next close.
2. The held amount is capped at the owned sleeve (never more than we own).

## Test expectations changed (old expectation -> rule that replaces it)
Old expectations encoded the reduce-only clamp to the readable net (the old rule) and the sole-sleeve cap (line 18, now
overridden). Each change below is justified by the rule named.
- test_core_close_to_target.py (36 checks). Old: a close above the readable net sent the net part reduce-only, e.g.
  ABOVE_NET (10 owned, 4 net) -> (True, 4.0). New: owned, not reduce-only, (False, 10.0). Replaced by: line 9 + Boss
  12:50Z. Same for CLOSE_ABOVE_NET, WALLET/HEADER CLOSE-ONLY above-net, NO_TRIM, NO_MIN_CHECK, OVERSIZED (old (True,8.0) ->
  (False,12.0)), LINE9_ABOVE_NET_EDGE, NET10_OWNED12 (old (True,10.0) + owed 2 -> (False,12.0), owed none), SHORT_SIDE_MIRROR
  (old (True,10.0) + owed -> (False,12.0), owed none). Unchanged: DUST, SWITCH-OFF, LEDGER_MAY_LAG (recovery, see open items),
  READABLE_FLAT (sends nothing), UNREADABLE (owned, not reduce-only), NET10_OWNED4 (old (True,4.0) -> (False,4.0)).
- test_core_owed_excess.py (19 checks). Old: SOLE_10_12 sent 10 reduce-only and owed 2; SHORT_MIRROR_SOLE sent 10 reduce-only.
  New: 12 not reduce-only; the exchange ends at -2 (and +2 for the short mirror); no owed. Replaced by Boss 12:50Z (owned size
  is not adjusted to the exchange net). MISMATCH_SHARED: old (True,10.0) reduce-only and the exchange ends flat -> new (False,
  12.0), exchange ends at -2. Replaced by Boss 12:38Z ruling (4): mismatch only alerts.
- test_core_c01_close_no_mid.py (5). Old: closes asserted reduce_only is True. New: False. Replaced by line 9 (not reduce-only).
- test_close_missing_follower_mid.py (4). Old: reduce_only True. New: False. Replaced by line 9. Price fallback check unchanged
  (item 3).
- test_core_owed_close_queue.py (17 -> 6). Removed: the engine-level excess/drain checks, which relied on the excess writer.
  Kept: the class-level checks (persist, dedupe, settle, opposite side, stuck). Replaced by: the removed writer (Boss 12:38Z,
  and the ruling above). Held-close behavior is tested in test_close_held_no_ownership.py.
- New tests: test_close_boss_rulings.py (8), test_close_held_no_ownership.py (8). Red before the change.

## Open items
- Ledger-lag branch (`ledger_may_lag=True`, exit recovery remainder): still caps the size at the readable net and sends
  reduce-only. Not changed; it is on the recovery path, which Boss's 12:50Z ruling covers only by analogy. Needs a decision.
- `_sole_sleeve_on_coin` has no callers now. `_owe_close_excess` has no callers. Both left in place for review.
- Owed entries persisted before this change (excess) are never drained again; they still raise the stuck alert.
- The BUILD_CONTRACT / FAILURES / ARCH-008 / LOGIC-006 / EXC-002 / EXC-007 documents were not found in the project folder.
