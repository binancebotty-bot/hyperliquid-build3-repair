# Job list for Dash (17:13 UTC)

Live lanes are not restarted just to add queue items, because a restart throws away in-flight work. Each live lane's brief already carries its current item. Dash, pick up these when a lane's result lands:

1. alert-liq-lock (27816): fix the failing alert-monitor test, push SHA, rerun at clean HEAD, report raw line. Next: the 66 RESTART-CRITICAL rows assigned to the alert area in GAP_TRIAGE.csv at 78b52938.
2. baseline-reds-2 (28464): fix the exit-3 collection error and Reviewer A's CHANGES_REQUIRED (7556772507). Next: remaining baseline reds.
3. pacing-owed (56588): Reviewer B items (7559287366). Next: owed-cap and wire-floor tests without stubs.
4. settle (55756): Reviewer B items (7559287366). Next: remaining SET-003 and SET-006 rows.
5. seed-b (56912): Reviewer B items (7559371983). Next: nine-wallet proof and the 10-day recovery test.
6. builder-flip (28344), disk-alert (50264), wallet (52028): first commit still pending. Report the first SHA, then take the RESTART-CRITICAL rows for their areas.
7. Unassigned, once a lane frees up: regression, engine, risk, lifecycle, order-network-pricing-health rows from GAP_TRIAGE.csv at 78b52938. Each relaunch needs its rows inlined in the brief, because lanes cannot read scratchpad files.
8. Reviews still owed: resting 3fa672e2 (script-pass only, no review yet), gate-census ab073152 and docs-reconcile 78b52938 (docs only, needs a docs review).
9. Known blockers: builder-flip and disk-alert commits were blocked by index.lock denials in the lane sandbox. Watch for repeats before counting them as work done.
