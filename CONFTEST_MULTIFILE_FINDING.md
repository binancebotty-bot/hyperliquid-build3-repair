# Why multi-file pytest runs are unsafe in `_archive/hl_stage2` — and why a conftest cannot fix it

**Status:** conclusion of the (b) work item, 2026-12-08. Supersedes the attempt to add a state-reset fixture.

## The symptom

Running several test files in ONE pytest process produces failures that do not exist per-file. Example: `pytest test_close_tolerance_20261208.py test_close_through_book_escalate_red.py` makes `test_recorded_checks_pass` fail with `failed checks: ['CLOSE_DIFF_VS_MID_LOGGED_NOT_BLOCKED']` and `rows=[]`.

Diagnostic tell: **every** single-test `-k` pair failed, not one particular test — so the contaminant is not one test's residue.

## The mechanism

1. `test_close_through_book_escalate_red.py` sets its environment **at module import**, before importing the Core:

```python
tmp = Path(tempfile.mkdtemp(prefix="close_escalate_"))
os.environ.update({
    "HL_LIVE_AUDIT_DIR": str(tmp), "HL_LIVE_ENV_FILE": "/nonexistent", ...
})
import HL_Live_Copy_Service_Core as c
```

2. The Core binds its paths from that environment **once**, at first import:

```python
AUDIT_DIR = Path(os.getenv("HL_LIVE_AUDIT_DIR") or str(_NETWORK_AUDIT_DIR))
LIVE_CONFIG_FILE = AUDIT_DIR / "live_config.json"
```

(plus `RECONCILIATION_CSV`, `STANDING_CLOSES_FILE`, `APPEND_ONLY_DIR`, all derived from `AUDIT_DIR`).

So whichever test imports the Core first wins: every later module's `os.environ.update()` is a no-op because the module is already bound. Writes go to the first test's directory while the later test asserts against its own `mkdtemp()` — hence empty rows and missing audit events.

## Why a fixture cannot fix it

A conftest fixture can delete files, but it cannot re-bind module-level constants of an already-imported module. `importlib.reload()` would give a second module object with stale references held by the first test's objects — strictly worse. The pre-existing `conftest.py` already encodes this: it carries `collect_ignore` for the script-style suites precisely because they execute at import and `sys.exit()`.

## The supported modes

- **One test file per pytest process**, fresh `TMP`/`TMPDIR`/`TEMP`/`HL_LIVE_AUDIT_DIR` per file — this is the contract the 194/199-file serial uses.
- **Script-style suites as subprocesses** (`python -u file.py`), which is what `conftest.py`'s docstring describes.

Never: a single pytest invocation collecting more than one file from this directory.

## Consequence for the (b) work item

The coordinator asked for a conftest reset so multi-file runs behave like per-file runs. That goal is not achievable without restructuring the Core's import-time binding, which would be an engine change with no test-driven justification. Recommendation: keep (a) — the per-file contract — as the gate, and treat in-process multi-file runs as invalid rather than as a defect to repair.

A one-line guard that fails loudly when a single invocation collects files from more than one script-style module would be cheap and honest, but it is optional: the contract plus this document covers it.
