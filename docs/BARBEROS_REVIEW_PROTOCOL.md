# BarberOS Review Protocol

This protocol applies to Hermes work executed from Telegram.

## Roles

- Local Ollama/Qwen executes read-only audits, approved edits, and verification.
- OpenCode cloud reviews plans and current diffs independently.
- The operator approves task scope and the final commit.
- Hermes coordinates the lifecycle and must stop on any failed gate.

## Required Lifecycle

1. `READ ONLY`: load the required context and inspect the current worktree.
2. `PREFLIGHT`: select exactly one queued task, record task ID, branch, and base SHA.
3. `PLAN REVIEW`: run the cloud worker for risky changes.
4. `EDIT MODE`: modify only the approved task files.
5. `VERIFY`: run focused tests, Django checks, migration drift checks, and the full suite when feasible.
6. `DIFF REVIEW`: inspect tracked and untracked files and run the Git review script.
7. `CLOUD DIFF REVIEW`: review the exact post-edit worktree snapshot when the task requires cloud review.
8. `REPORT`: create the durable report and update the queue only after verification.
9. `HUMAN COMMIT`: commit only after the final gate passes and the operator approves.

## Cloud Verdicts

The worker must return a first line with exactly one of:

- `VERDICT: APPROVE`
- `VERDICT: CHANGES_REQUIRED`
- `VERDICT: BLOCK`
- `VERDICT: CLOUD_CONTEXT_MISMATCH`

Missing, malformed, timed-out, or unrelated cloud output fails closed. Only
`APPROVE` can satisfy the final gate.

## Evidence

A receipt must bind the review to the current worktree with task ID, base SHA,
branch, changed-file hashes, surface digest, reviewer, model, timestamp, and
response hash. A stale or incomplete receipt is invalid.

## Git Rules

- Never execute task work directly on `main`.
- Never reset, clean, checkout, force-rebase, or discard dirty changes automatically.
- Treat every untracked implementation, test, migration, and report file as unverified until reviewed.
- Keep one task per branch/worktree.
- Use `tools/barberos_task_gate.sh` for the read-only audit, preflight, and final evidence checks.

## Stop Conditions

Stop and report instead of guessing when the PDF conflicts with code or docs,
the current worktree cannot be classified, tests fail, a cloud receipt is
missing, the cloud context mismatches, or a task exceeds its declared scope.
