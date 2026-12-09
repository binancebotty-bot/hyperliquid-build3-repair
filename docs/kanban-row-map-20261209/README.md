# Kanban row-to-task map (20261209)

Source: read-only copy of `~/.hermes/kanban_cleared_20261202T123201Z/kanban.db.snapshot` (copied to scratch; the original was not written). Matrix: `certification/certification_matrix.csv` at f8a3e117 (832 rows).

Board facts:
- Live `~/.hermes/kanban.db` has 0 tasks (cleared 2026-12-02).
- Snapshot: 2061 tasks. Status: archived 1461, done 409, blocked 82, scheduled 69, todo 24, ready 15, triage 1. 11,187 task runs.

Row coverage:
- 417 of 832 matrix IDs appear in at least one Kanban task title, body or result.
- Only 2 matrix rows have a `done` task mentioning them (ENG-INV-01 and one other; see CSV).
- 415 matrix rows have a mention only in archived or other-status tasks.
- 415 matrix rows have no Kanban mention at all.

Evidence quality in the snapshot:
- Of 409 done tasks, 26 carry a commit SHA in `result`, 15 carry PASS in `result`, and 4 carry a `branch_name`. The `completion_contract` column is empty for all done tasks.
- Of 1461 archived tasks, 146 carry a SHA in `result` and 186 carry PASS.
- Blocked tasks have no result.

Columns of KANBAN_ROW_TASK_MAP.csv: matrix_id, area, feature, kanban_tasks_mentioned (count), done_tasks, archived_tasks, tasks_with_sha_in_result, tasks_with_PASS_in_result, status.

Not yet done: the per-row SHA diff against the candidate, and the `task_runs` summaries (11,187 rows) which may hold further test output and were not analysed.
