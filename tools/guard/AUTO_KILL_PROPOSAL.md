# Proposal: auto-stop a hung copy engine (for Boss to decide)

Status: proposal only. Nothing here is implemented or installed.

## Problem
The guard now reports a hung engine (process alive, heartbeat `live_service_state.json` stale) and writes `engine_hung.alarm`. It does not restart it, because a second engine is refused by the single-engine lock. A hung engine therefore stays hung until a person acts.

## Proposed rule
1. Trigger only when the heartbeat has been stale for at least 30 minutes continuously.
2. Act at most once per hour.
3. Act only when no order send is in flight. The engine's own state must show no pending send.
4. Stop gracefully first: ask the engine to exit and wait up to 60 seconds. Force-kill only if it has not exited.
5. Never touch positions or orders. A stop changes no exchange state. The next start reconciles from the ledger.
6. Write an audit row and a sticky alarm for every auto-stop. The guard then starts the engine as usual, and the start is audited.

## Why not now
- The graceful-stop signal is not yet proven on this engine. It needs a test on copied state first.
- The "no send in flight" check needs a field the engine writes. I have not confirmed one exists.
- A forced kill during a send could leave an unknown order state. That risk needs Boss's sign-off, not a guard decision.

## What Boss decides
- Approve the 30-minute threshold and the once-per-hour cap, or name different ones.
- Approve graceful-stop-then-force, or require a person to stop a hung engine.
