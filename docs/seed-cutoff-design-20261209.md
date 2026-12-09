# Seed cutoff design (SEED-FIX-B, 20261209)

Status: proposal for Reviewer B. No code in this document is merged. Base: fix/seed-b-20261209 at 2875d7d1.

## Problem

Today the copy cutoff is decided in four places, and four writers touch the same runtime state file:

- Cutoffs: `enabled_at_ms` (config, `ConfigManager.enabled_at_ms`), `live_start_ms` (DedupeStore, written by the constructor), the per-leader cursor `last_leader_poll_cursor_ms` (poll), and `zero_generation_consumed` (seed commit).
- Readers that use the old cutoff: `DedupeStore.pre_enable` (~L3748), the WS start (~L15709), config reload (~L13365), and the CSV path.
- Writers of the state file: `ServiceStateWriter._write_core_state` (rebuilds from a fixed key list, so any key not listed is dropped), the constructor (~L11626), `copy_poll_once` (~L13306), the poll cursor block at the end of the cycle, and `_seed_pristine`.

The consumed-marker bug (correction 2) is one instance of this. Each writer rebuilds the file from its own view, so keys owned by another writer disappear.

## Proposal

1. One owner of the state file. Only `ServiceStateWriter` writes `CORE_RUNTIME_STATE_FILE`. Every other writer calls `commit_state(mutator)` on it.
2. `commit_state(mutator)` runs under `RUNTIME_STATE_LOCK` and does: strict load, then refuse if the file is unreadable (one chokepoint, no per-writer checks), then apply the mutator to the loaded dict, then one atomic write. It never rebuilds from scratch. Each writer changes only the keys it owns.
3. One cutoff record. `seed` = `{generation_id, consumed, cutoff_ms: {wallet: ms}}`, committed by `commit_state` together with the zero marker's consumption, before any ingress starts. Startup order: strict load, evidence check, seed commit (only with an unconsumed `ZERO_AUTH.json` generation), then start WS and CSV ingress.
4. One reader for the cutoff: `copy_cutoff_ms(wallet)` returns the seeded cutoff, or None. `pre_enable`, the WS filter, the CSV filter and the reload path all call it. `enabled_at_ms` is used only for the recovery backfill (a missing cursor on non-empty state), never as a silence threshold.
5. Config reload changes wallet settings only. It never changes the cutoff record.

## Net code change

Expected to be negative or near zero:
- Remove the `live_start_ms` fallback in `DedupeStore.pre_enable` and the constructor's `live_start_ms` write.
- Remove the separate cursor write in the end-of-cycle block and in `_seed_pristine`; both go through `commit_state`.
- Replace the fixed key whitelist in `_write_core_state` with a merge of the loaded dict.

## Open decisions for Reviewer B

- Whether `live_start_ms` survives as a field, or is replaced by `seed.cutoff_ms`. Proposal: replaced, with a one-time migration from existing state files.
- Migration of state files that already contain `live_start_ms` and cursors: read both, write only `seed`.
- Whether the WS and CSV filters should compare against `copy_cutoff_ms` only, or also against the dedupe set. Proposal: cutoff first, dedupe second, as today.

## Tests required

- Crash injection between the seed commit and the first ingress: no cursor is re-seeded on restart.
- Byte-compare of the state file after all writers drain: unchanged except for owned keys.
- Corrupt state and corrupt marker: nothing written, nothing read, status not POLL_OK.
- WS and CSV overlap with a config reload in between: one shared cutoff.
- Nine-wallet pristine start and the 10-day recovery test: unchanged.
- Mutation: a second writer that rebuilds the file must fail the byte-compare test.
