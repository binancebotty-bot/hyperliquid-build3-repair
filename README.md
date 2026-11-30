> **Which code runs?** Read [WHAT_RUNS.md](WHAT_RUNS.md) first: the engine, the UI, the testnet config, and what is not ours. Superseded branches are listed in [SUPERSEDED.md](SUPERSEDED.md).

# Hyperliquid Build 3 Repair

Purpose: repair the proven Build 3 live copy engine without creating Build 5.

## Roles
- **Richard / Operator** — objective, risk and LIVE authority.
- **Architect** — owns `ARCHITECTURE.md`; wakes only on architectural escalation.
- **Controller** — current ChatGPT controller thread; reviews exact committed evidence and issues one bounded next action.
- **Hermes** — sole implementation writer.

## Read order
1. `ARCHITECTURE.md`
2. `CONTROL_STATE.json`
3. `OPERATING_PROTOCOL.md`
4. `BOOTSTRAP.md`

Do not reconstruct project history unless a current gate explicitly requires it. GitHub high-water state is authoritative for project control.

## Immediate state
No production repair is authorised yet. First gate is a provenance-only import of the exact terminal Build 3 source into this repository, unchanged, so subsequent repair commits have meaningful diffs.
