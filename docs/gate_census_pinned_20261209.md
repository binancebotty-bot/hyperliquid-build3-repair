# Core gate census pinned to `f8a3e117`

**Pin:** `f8a3e117b95d82fafaad6fcfd33cfa8846f7cd65`  
**Source:** `_archive/hl_stage2/HL_Live_Copy_Service_Core.py`  
**Branch:** `docs/gate-census-pinned-20261209`  
**Rows:** [`gate_census_pinned_20261209.csv`](gate_census_pinned_20261209.csv)

The CSV inventories Core's conditional pre-send, close, replay, booking, and cycle-entry gate/block reasons. Each row gives source line(s), whether the code can emit the reason, the invariant it enforces (or `none`), and a disposition. Related statuses from one decision path are grouped in a row. `Yes` means the code path can emit the status when its condition occurs; it does not claim that the condition occurred during this review.

## Findings

The send path checks intent and replay freshness, readable settings, the master-send state, entry-only policy, pending-close and close-fault state, one-sided books, ownership evidence, liquidation parity, pending-exit reservation, supported symbol and sender state, price and sizing, order caps, and final wire validity. Core also records holds and retry reasons when a safely ownable close is below lot/notional minimum or entry truth is temporarily unreadable.

Close and booking review confirmed that ownership refusals for closes are placed in the owed-close queue (`_hold_close_no_ownership`, lines 6400-6417); the pre-send ownership gate requires matching ledger, exchange, and wallet-sleeve evidence (6419-6494); close wire planning caps to fill-proven/current sleeve size and exchange position (7136-7198); and copy-fill booking retains real fill evidence while recording an ownership breach (10376-10390). Sub-lot and sub-minimum closes remain deferred only when they can be safely owned (9225-9263, 9491-9525). These paths protect ownership, preserve owed work and durable evidence, and prevent duplicate or oversized closes.

Cycle reasons `SENDER_KEY_NOT_VALID`, `WS_FEED_STALE`, `COPY_POLL_STALE`, `UNRECONCILED_FILLED_SENDS`, `TOO_MANY_ACTIVE_WALLETS`, `DAILY_LOSS_UNREADABLE`, and `SCOPE_SWEEP_PENDING` pass through the alert-only override when `HL_LIVE_GATES_ALERT_ONLY` is true (default true), producing `GATE_WOULD_BLOCK` while entries proceed. Those fail-open rows are **NEEDS-OWNER**. `DAILY_LOSS_LIMIT_REACHED` and `BUILDER_DEX_LIST_UNAVAILABLE` remain hard entry stops and are **KEEP**. Other enumerated send, ownership, dedupe, close, replay, and wire guards are **KEEP** because their code paths enforce a stated safety, authority, ownership, duplicate-prevention, or durable-evidence invariant.

No row is marked **DELETE**: review of the send, close, and booking paths found no gate that can be safely removed without weakening an identified invariant. Consequently, all `safe_to_remove_loc` cells are `none`; there is no engine LOC proposed for removal. This census changes documentation only.

## Evidence and limits

The cached `graphify-out/GRAPH_REPORT.md` was consulted first. It was built from `81c394bd`, so it was used for navigation only. `graphify query gate` and `graphify explain HL_Live_Copy_Service_Core` were run with the available Python 3.14 interpreter; the graph data does not contain a Core entry for this checkout. All dispositions and source lines were checked against the pinned Core source at `f8a3e117`.

The checkout HEAD was `f8a3e117b95d82fafaad6fcfd33cfa8846f7cd65`. No engine code, `CONTROL_STATE.json`, keys, live configuration, or runtime state was changed. No mainnet access, restart, deployment, or GitHub issue post was performed. Pytest verification and commit/push results are reported with the task completion record.
