# Strict Git Review

The remote BarberOS repo is intentionally kept as the execution source, but it currently contains uncommitted work from multiple task passes. Do not treat a green historical report as proof that the current worktree is green.

## Review Command

From `/home/adrianp1024/projects-backup/barbershop_os`:

```bash
tools/review_barberos_diff.sh
tools/review_barberos_diff.sh --tests
```

Use `--strict` only after every untracked file has been explicitly reviewed. The script never stages, commits, resets, cleans, or deletes files.

For task completion, use `tools/barberos_task_gate.sh` in addition to this
inventory script. Cloud receipts belong outside the repository under
`/home/adrianp1024/.hermes/barberos-reviews/` so creating evidence cannot alter
the reviewed worktree digest.

## Required Human Review

- Review `git status --short --untracked-files=all`.
- Review both tracked diffs and untracked implementation/tests.
- Review `git diff --check`.
- Review model/migration/API/permission changes together.
- Confirm focused tests and full suite results from the current worktree.
- Confirm the task report matches the actual changed files.
- Confirm cloud review was run for schema, tenancy, permissions, migrations, or architecture changes.
- Confirm the final receipt contains the exact base SHA, reviewed HEAD, branch, scope, surface digest, file inventory, reviewer, model, timestamp, response hash, and current test evidence.
- Confirm `tools/barberos_task_gate.sh --final` passes on a non-`main` task branch.

## Current Baseline

- `HEAD`: `43fa09f`.
- The worktree is not clean and has changes from prior corrective tasks plus unverified TASK-015 Availability API files.
- Do not create a commit until the TASK-015 correction is complete and all changed files are intentionally grouped.
