# Candidate-15 handover (integration/candidate-15)

Engine SHA for the 50-run loops and the PC latency run: see "Test evidence" below. Status: NOT deployed. Gates G1 to G7 are not passed.

## Deviations for Boss to ratify
1. Closes send the owned size, not clamped to net (line 9, 18 Nov rule). The coordinator ruled that line 9 stands.
2. Within-net reduce-only: a reduce-only close is sent when the close lies inside the readable net.
3. Ledger-may-lag clamp in the close plan (C-01 keeps closes unblocked when the follower mid is missing).
4. Ledger-vs-exchange mismatch guard on the closing side (826801e, 9542e0c): a reduce-only send at the readable net, the excess owed and alerted (OWED_CLOSE_EXCESS). Same-side mismatch keeps current behaviour and raises an alert.
5. Liquidity floor: opens and adds below 10,000 USD 24h notional are blocked. Unset means 10k on testnet and off on mainnet. Unreadable volume blocks opens. Closes are never blocked. NEW.
6. Symbol blocklist (header Global Controls): a saved list blocks opens and adds only. Unset means no list. No default list. NEW.
7. Global controls UI: the saved list is shown. An unchanged list is not sent. Clearing a non-empty list needs confirmation and confirm_clear_blocklist. NEW.

## Blocklist
The 96-entry list recovered from PC history was removed at Boss's instruction (30 Nov): the 10k 24h volume filter replaces it. The blocklist is now empty by default and only blocks what is saved from the header Global Controls.

## Open gaps
- Owed-close queue (line 8): BUILT in f00e4508. The owed part of an owned close above the readable net is persisted (owed_closes.json in the audit dir) and re-sent by the leader's next close on that coin, capped at the readable net and at the owed amount. Limits: (a) no timer pass, so the owed part waits for the leader's next close on that coin; (b) it settles only the filled part of a drain; the unfilled part stays owed; (c) a drain follows only while our ledger sleeve still sits where the owed part was recorded, and a flat sleeve or a flat readable net clears it; (d) one OWED_CLOSE_STUCK alert after 15 min, raised only when a close runs.
- Exit replay after restart: NOT changed. Current behaviour: exits and reduces are not confirmed in the JSONL, so they are re-attempted after a restart (design note: /mnt/attach/project-files/notes/exit_id_persistence_design.md; not in the repo). Open questions for the coordinator before any skip-side logic: (1) can a restart land between the send and the ledger update for a fill the exchange already filled? (2) are held exits confirmed before they are sent? The fail-safe baseline is re-send, never skip; reduce-only and the sleeve cap bound a double attempt. Restart test of the current behaviour: test_core_exit_replay_restart.py, 7/7 (characterisation: it passes at HEAD and locks re-send, never skip; it is not red-first because the behaviour already exists).
- Home-card $0.00 fix (161abf1) is merged in 0a5ac624: UNKNOWN for missing PnL, WIN, avg trade, req lev and open values. test_ui_home_card_unknown_values.py 7/7 (pytest).
- Paid-guard override: Boss allowed it on 30 Nov for test files and clean re-runs only.
- 50-run loops: fill_lag and missed_entry. See the evidence below.

## Latency: host and method
- Official numbers: run on Boss's PC by the second Hermes worker, on 5c759e38. 15 of 15 runs under 2 s. Median p95 944 ms, max 1671 ms.
- Container numbers (p95 1.7 to 3.1 s) are NOT valid for this gate.
- 0450e866 and 2762ce25 change two engine lines on the decision and payload paths (is_symbol_allowed, the _eff_block payload). Measured 6.8 us per lookup. Not re-run on the PC for these SHAs; re-run if the gate needs the exact SHA.

## Test evidence
- Full suite at 2762ce25: 113 test files, rc=0.
- missed_entry 50-run loop on 0450e866: 50 of 50, TOTAL=89 FAILED=0. The engine is byte-identical at 2762ce25 (git diff 0450e866 2762ce25 -- HL_Live_Copy_Service_Core.py is empty).
- fill_lag 50-run loop on 2762ce25: see the commit message and the coordinator report.
