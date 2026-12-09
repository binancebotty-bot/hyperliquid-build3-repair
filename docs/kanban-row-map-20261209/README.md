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

## Union across all Kanban copies (update, 20261209 16:xx)

Copies read-only in scratch (originals untouched). Per source, tasks and done:
- 01 kanban.db.bak-notifysubs-20261106210151: 1342 tasks, 5 done
- 02 kanban.db.bak-notifysubs-20261107_084045: 1416 tasks, 24 done
- 03 kanban_cleared_20261202T123201Z snapshot: 2061 tasks, 409 done
- 04 kanban_archives/20261101_clean_slate/kanban.db.bytbackup: 3363 tasks, 1386 done
- 05-14 clean_slate per-board backups: 6, 3, 167 (47 done), 216 (107 done), 4, 1, 3, 1, 1, 1 tasks
- 15 state/kanban_backups/kanban-20261119-100840.db: 2060 tasks, 409 done (same data as 03)
- 00 live kanban.db: 0 tasks

Union, deduplicated by task id: 5827 tasks, 1966 done.

Row coverage (KANBAN_ROW_TASK_MAP_ALL.csv): 411 matrix IDs have a done task mentioning them, 6 have a non-done mention only, 415 have no mention.

`union.json` is a per-task index: status, sources, title (200 chars), SHAs and PASS flag from result.

Not checked: whether a done task's SHA matches the code under test, and the 11,187+ task run summaries.
