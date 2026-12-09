# Core gate census pinned to `f8a3e117`

**Pin:** `f8a3e117b95d82fafaad6fcfd33cfa8846f7cd65`

**Source:** [`_archive/hl_stage2/HL_Live_Copy_Service_Core.py`](../_archive/hl_stage2/HL_Live_Copy_Service_Core.py)

**Branch target:** `docs/gate-census-pinned-20261209`

**Rows:** [`gate_census_pinned_20261209.csv`](gate_census_pinned_20261209.csv)

The CSV now records the controlling source site, condition, affected lifecycle, named invariant, ruling, and disposition. Semicolon-separated source sites from the prior census are split into separate rows. Statuses distinguish retained controls, booking evidence, alert-only behavior, removal candidates, and unresolved ownership.

## Added sites

The seven omitted gate sites are now present independently:

| Source site | Gate | Invariant |
| --- | --- | --- |
| 5346–5347 | `MAINNET_FOLLOWER_NOT_CONFIRMED` | ENG-INV-14 |
| 5358–5363 | Master send switch and close-only mode | ORD-001; UI-WALLET-005 |
| 12552–12554 | `PRE_START_HISTORY_SILENT` | ENG-INV-13 |
| 12682–12688 | `PRE_CUTOVER_NOT_SENT` | ENG-INV-13 |
| 8282–8292 | Final per-order notional cap | RISK-004 |
| 8293–8298 | Dynamic `_validate_final_wire_order` refusal | ORD-001; RISK-004 |
| 5670–5674 | Unreadable startup send/reconciliation audit | ORD-006; ENG-013; SET-005 |

The first `COPY_ACCOUNT_BASELINE` at 13155–13158 is also listed as **BOOKING** evidence under ENG-008. It baselines historical fills without ledger mutation or trade authority; it is not counted as an additional gate.

## Close and ownership ruling

The close size invariant is the Dec. 7 owned-sleeve rule. The exact ownership primitive is `SenderGateway._sleeve_now(intent)`, which reads `ManualLedger.sleeve(wallet, coin)["signed_size"]`; `SenderGateway._cap_close_wire_size` then subtracts standing-close size and reserves remaining capacity through `ManualLedger.reserve_close(sleeve_id, intent_id, size, available)`. The retained rule is sleeve cap only.

The aggregate exchange-flat branch at 7163–7179 is listed separately as a **REMOVE-CANDIDATE** because it vetoes an owned close when opposing sleeves net to zero and clears owed work based on that aggregate flat result. The Dec. 7 owned-sleeve ruling supersedes that veto. The source still contains the branch; this census records the conflict and the exact candidate scope without changing Core.

When exchange net remains unknown after the re-read (7156–7162), the path does not clear owed state. Unknown exchange truth is not flat proof. The ownership refusal rows also distinguish branches that call `_hold_close_no_ownership` from proof and sign-conflict refusals that do not; that helper's writes are best-effort and are not described here as durable evidence.

## Evidence and limits

The graphify cache is stale for this source pin, and no Graphify query/explain tool was available in this session. I used targeted reads of the pinned source around each recorded site. The added test checks that the seven omitted gates remain separate and named, that baseline booking is not mislabeled as a gate, and that the close cap, aggregate-flat conflict, exact ownership primitive, and unknown-net owed rule stay distinct.

This is a documentation census plus a regression test; it does not change engine behavior. In particular, the aggregate-flat source branch remains a separately identified removal candidate for the owning code change. No live engine, UI, wallet, exchange/order endpoint, or runtime account was accessed.
