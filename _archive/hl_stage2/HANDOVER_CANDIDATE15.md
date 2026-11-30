# Candidate-15 handover (integration/candidate-15)

Engine SHA for the 50-run loops and the PC latency run: see "Test evidence" below. Status: NOT deployed. Gates G1 to G7 are not passed.

## Deviations for Boss to ratify
1. Closes send the owned size, not clamped to net (line 9, 18 Nov rule). The coordinator ruled that line 9 stands.
2. Within-net reduce-only: a reduce-only close is sent when the close lies inside the readable net.
3. Ledger-may-lag clamp in the close plan (C-01 keeps closes unblocked when the follower mid is missing).
4. Ledger-vs-exchange mismatch guard on the closing side (826801e, 9542e0c): a reduce-only send at the readable net, the excess owed and alerted (OWED_CLOSE_EXCESS). Same-side mismatch keeps current behaviour and raises an alert.
5. Liquidity floor: opens and adds below 10,000 USD 24h notional are blocked. Unset means 10k on testnet and off on mainnet. Unreadable volume blocks opens. Closes are never blocked. NEW.
6. Symbol blocklist: the 96 entries saved on the PC are the testnet default while the saved list is unset. A saved list (even []) wins. Opens and adds only. NEW.
7. Global controls UI: the effective list is shown. An unchanged list is not sent. Clearing a non-empty list needs confirmation and confirm_clear_blocklist. NEW.

## 10 inferred blocklist entries (not quoted, verify before ratifying)
ENA, FARTCOIN, HYPE, ONDO, PUMP, TAO, VVV, XMR, XPL, ZEC. Source: hermes-gpt-control PR #8 comment 7270412688, which says these are the entries on disk before the 87-market expansion, by subtraction (96 - 86). HYPE, XMR, ZEC and ONDO are major markets; check them against Boss's intent.

## Open gaps
- Line 8 owed queue is not built. A refused close rests at the leader price and stays owed until flat, but there is no owed queue.
- Exit replay is parked. It could leave a close unsent.
- Home-card $0.00 fix is on 161abf1 (G3 branch) and is not in this branch.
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
