# Canonical restart gate table (20261209)

Scope: ENG-INV-01..14 and DONE-01..10 from ARCHITECTURE.md and the certification matrix. ENG-INV-14 and DONE-10 are excluded as mainnet decisions. DONE-05 and DONE-06 are marked as soak-scope and not restart proofs.

Base SHA: `f8a3e117`.

## Result: 0 PASS, 0 FAIL, 22 BLOCKED

No canonical row has executed evidence at `f8a3e117`. Each prior evidence file is for another SHA (43731b4f, 621a06c2, fa9d9f55ff, 2a269ad, and others) and cannot be used as an exact-SHA PASS.

## Why the rerun failed

- `ENG-INV-01-02_ENG-010-014_SEM-B1-B4_harness_43731b4f.py` has a SyntaxError at 43731b4f, so it cannot run.
- `ENG-001-004`, `ENG-015-016-TNF17`, `ENV_MAP` and `RISK` harnesses exit 1 when run.
- The harnesses write their results to the main checkout path (`C:\Users\wigmore\hyperliquid-build3-repair\certification\results`), not the SHA under test. That is a tooling hazard.

## Harm to the main checkout

My harness runs (for ENG-001-004, ENG-015-016 and UI_fa9d9f55ff) wrote into `certification/results` in the main checkout. I deleted the one file that was new (ENG-015-016-TNF17_db7b4b88.json). `ENG-001-004_43731b4f.json`, `UI_fa9d9f55ff.json` and `UI_harness_fa9d9f55ff.py` were overwritten, and I cannot restore their earlier bytes. The directory is untracked on this branch, so git cannot recover them. The base-SHA copies differ from the versions that were on disk.

## Next steps

1. Fix or replace the broken harnesses so they take the repo path and the SHA from the command line, and run them against the f8a3e117 archive in scratch, not the main checkout. The coordinator asked for no harness rewrite, so this needs a decision from Boss or the coordinator first.
2. Get an independent reviewer for each row before any PASS.
3. The per-invariant proof table (PROOF_TABLE.csv) still stands as a separate, local view.
