# Cached reads on the send path: trade-off for a later ruling

Status: NOT built. Written 2026-12-06 for Boss and the coordinator to judge. Coordinator ruling: do not cache the
mid, exposure or equity reads yet. This page is the trade-off only.

## What it would save

Measured on the testnet audit (144 sends, median): the prewarm reads take 0.59 s before the send lock, and the
exchange call takes 0.96 s. Caching the prewarm reads would remove most of the 0.59 s. That alone moves the
structural floor from about 2.1 s median to about 1.5 s median. Any other gain comes from the feed or the exchange.

## The reads involved (all in `IntentBuilder.prewarm` and `_prefetch_exposure`)

| Read | Used for | Stale value effect |
|---|---|---|
| Follower mid (`follower_mid`) | Limit price and marketable band | Price off by the mid drift; entries can rest or cross at the wrong level |
| Follower exposure (`_prefetch_exposure`) | Headroom and "already held" checks | Could allow an entry that the true exposure would block |
| Leader equity (`leader_equity`) | Proportional sizing (copy size = leader size x our/leader equity) | Copy size wrong by the equity drift ratio |
| Leader mid (cross-network only) | Compares leader price with our send | Could pass or block a send on a stale comparison |

## Worst cases

- Entries: a stale leader equity over-sizes or under-sizes the copy by the drift ratio. A 5 percent stale equity
  means a 5 percent wrong size on that fill. A stale exposure could let a fill exceed the headroom it should not.
- Closes: closes must never be delayed or blocked for freshness. A cached read on a close path would only ever be
  used for the price band, never to refuse or shrink the close. This must be enforced in code and tested.
- Leader equity moves slowly; mids move fast. Caching mids is the riskiest part; equity is the safest candidate.

## Proposed bounds if approved (for judgment)

- Cache only leader equity, with a max age of 10 s, and only for entries. Refetch past 10 s.
- Never cache mid or exposure for entries; those stay live.
- Closes bypass the cache entirely and are never refused on cache age.
- Every send row records the age of each cached value it used, so a wrong size can be traced afterwards.

## What would decide it

Boss to rule on: (1) whether equity-only caching with a 10 s bound is acceptable, (2) whether a 10 s equity age is
enough, given the leader equity changes only when the leader trades, and (3) whether to measure the real gain
on testnet before deciding.
