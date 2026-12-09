# INVARIANT_MAP (2026-12-09)

Scope: the ten parallel lanes. Source of invariant IDs: `certification/MASTER_PRODUCT_INVARIANTS_AND_CERTIFICATION.md` (family table, section "ID" rows). The Boss rules checklist lives at `hermes-gpt-control/PROTOCOL/BOSS_RULES.md`; it was not read line by line for this map.

Method and limits: each lane's mapping below is at family level, taken from the lane's commit message, Codex's report and the file list. It is NOT a hunk-by-hunk proof. Hunk-level checking against each row's text is still required before merge.

| Lane | Branch | Head | Invariant rows satisfied (family, IDs) | Unmapped change |
|---|---|---|---|---|
| seed-b | fix/seed-b-20261209 | 49bc4fb8 (no change yet, re-run in progress) | ENGINE ENG-INV restart at every lifecycle point; LIFECYCLE LIFE-* crash and restart | None known. Re-run must show red tests for HIGH1 and HIGH3 |
| alert-liq-lock | test/inv-alert-liq-lock-20261209 | 4a974a94 | HEALTH-001..005 (local failure isolation, diagnostics never blocking) | Test only; no production change |
| pacing-owed | fix/pacing-owed-20261209 | c1c2404a (already on origin) | ORDER ORD-001..008 (exactly-once, pre-send reservation, rounding) | cloid forwarding check: none found |
| disk-space-monitor | alert/disk-space-monitor-20261209 | 0c6be2f1 | HEALTH-004, HEALTH-005 (diagnostics never blocking) | Alert-only. Must not import issue #3 notifier or auto-rearm. Verify in diff |
| baseline-reds-2 | fix/baseline-reds-2-20261209 | ad1a7856 | ORD-001 exactly-once; SETTLE-004 (crash before oid); ORD pre-send reservation | Release-on-uncertain dedupe change is a semantics change. Needs an invariant row check against ORD-001 |
| gate-census | docs/gate-census-pinned-20261209 | 25917a8c | RISK-* controlling gates (sleeve cap, owned-sleeve rule); SETTLE reconciliation gate | Docs and test only. Aggregate-flat branch flagged as removal candidate in Core, not removed |
| wallet-ui013 | fix/wallet-ui013-20261209 | 8ce411f1 | UI-WALLET-004 (disable), UI_WALLET_013 (follower account wallet never enabled) | None known |
| health-stale-truth | fix/health-stale-truth-20261209 | 571373c6 | HEALTH-002 (truth freshness), RISK stale containment (ENTRY/ADD only) | Changes ENTRY/ADD guard only; EXIT/REDUCE untouched, as HEALTH-002 requires |
| launcher-pin | fix/launcher-pin-20261209 | 0026ea31 | LIFECYCLE LIFE-* (start, version identification), F25 identity | Stub tests only; no engine launch performed |
| settle-producers | fix/settle-producers-20261209 | 81da5ade | SETTLE-001 (crash before oid, no-oid reconciliation), SETTLE-003 (unknown with all-scope no-fill proof releases reservation) | None known |

## Flags for removal review
- Gate census: the aggregate-flat veto branch in Core is still present. It is a removal candidate, not a removed item. The reviewer asked for it to be decided, not silently kept.
- baseline-reds-2: the dedupe release-on-uncertain change needs confirmation against ORD-001 before it is kept.
