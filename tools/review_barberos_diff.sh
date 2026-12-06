#!/usr/bin/env bash
set -euo pipefail

ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"

strict=0
run_tests=0
task=""
base_sha=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --task) task="${2:?--task requires a task id}"; shift 2 ;;
    --base-sha) base_sha="${2:?--base-sha requires a commit sha}"; shift 2 ;;
    --strict) strict=1; shift ;;
    --tests) run_tests=1; shift ;;
    --help)
      printf '%s\n' 'Usage: tools/review_barberos_diff.sh [--strict] [--tests] [--task TASK-XXX] [--base-sha SHA]'
      exit 0
      ;;
    *) printf 'Unknown option: %s\n' "$1" >&2; exit 2 ;;
  esac
done

printf '%s\n' '== repository =='
printf 'root: %s\n' "$ROOT"
printf 'branch: %s\n' "$(git branch --show-current)"
printf 'head: %s\n' "$(git rev-parse HEAD)"
if [[ -n "$task" ]]; then printf 'task: %s\n' "$task"; fi
if [[ -n "$base_sha" ]]; then printf 'base_sha: %s\n' "$base_sha"; fi

printf '%s\n' '== status =='
git status --short --untracked-files=all

printf '%s\n' '== tracked diff =='
git diff HEAD --stat
git diff HEAD --name-status

printf '%s\n' '== untracked files =='
git ls-files --others --exclude-standard

printf '%s\n' '== whitespace =='
if ! git diff --check || ! git diff --cached --check; then
  printf '%s\n' 'FAIL: whitespace errors found.' >&2
  exit 1
fi

printf '%s\n' '== sensitive-file guard =='
if git status --short --untracked-files=all | grep -E '(^|/)(\.env([.].*)?|auth[.]json|.*(token|secret|credential).*)$' >/dev/null; then
  printf '%s\n' 'FAIL: sensitive-looking file is in the review surface.' >&2
  exit 1
fi

printf '%s\n' '== architecture-sensitive paths =='
if git diff HEAD --name-only | grep -E '^(infra/|docker-compose|Dockerfile|backend/.*/migrations/|backend/apps/(accounts|tenants|payments)/)' >/dev/null; then
  printf '%s\n' 'NOTICE: cloud review or explicit architecture gate applies to changed paths.'
fi

if [ "$run_tests" -eq 1 ]; then
  printf '%s\n' '== backend verification =='
  if [ ! -x "$ROOT/backend/.venv/bin/python" ] && [ ! -x "$ROOT/.venv/bin/python" ]; then
    printf '%s\n' 'FAIL: expected repository .venv runtime was not found.' >&2
    exit 1
  fi
  if [ -x "$ROOT/.venv/bin/python" ]; then
    python_bin="$ROOT/.venv/bin/python"
  else
    python_bin="$ROOT/backend/.venv/bin/python"
  fi
  (cd "$ROOT/backend" && "$python_bin" manage.py check)
  (cd "$ROOT/backend" && DJANGO_ALLOW_TEST_DB=1 "$python_bin" -m pytest -q)
fi

if [ "$strict" -eq 1 ]; then
  if git status --short --untracked-files=all | grep -E '^\?\?' >/dev/null; then
    printf '%s\n' 'FAIL: strict review requires every untracked file to be explicitly reviewed.' >&2
    exit 1
  fi
fi

printf '%s\n' 'REVIEW SCRIPT COMPLETE'
