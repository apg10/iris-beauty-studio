#!/usr/bin/env bash
set -euo pipefail

ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"

mode="audit"
task=""
base_sha=""
receipt=""
report=""
scope_file=""
run_tests=0

usage() {
  cat <<'USAGE'
Usage:
  tools/barberos_task_gate.sh --audit
  tools/barberos_task_gate.sh --preflight --task TASK-XXX --base-sha SHA
  tools/barberos_task_gate.sh --final --task TASK-XXX --base-sha SHA \
    --receipt PATH --report PATH --scope-file PATH

The gate is read-only. It never stages, commits, resets, checks out, cleans,
or deletes files. A final gate fails closed unless the cloud receipt matches
the current worktree surface exactly.
USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --audit) mode="audit"; shift ;;
    --preflight) mode="preflight"; shift ;;
    --final) mode="final"; shift ;;
    --task) task="${2:?--task requires a task id}"; shift 2 ;;
    --base-sha) base_sha="${2:?--base-sha requires a commit sha}"; shift 2 ;;
    --receipt) receipt="${2:?--receipt requires a path}"; shift 2 ;;
    --report) report="${2:?--report requires a path}"; shift 2 ;;
    --scope-file) scope_file="${2:?--scope-file requires a path}"; shift 2 ;;
    --tests) run_tests=1; shift ;;
    --help) usage; exit 0 ;;
    *) printf 'Unknown option: %s\n' "$1" >&2; usage >&2; exit 64 ;;
  esac
done

printf '%s\n' '== BarberOS task gate =='
printf 'mode: %s\n' "$mode"
printf 'root: %s\n' "$ROOT"
printf 'branch: %s\n' "$(git branch --show-current)"
printf 'head: %s\n' "$(git rev-parse HEAD)"

printf '%s\n' '== current status =='
git status --short --untracked-files=all

printf '%s\n' '== whitespace =='
git diff --check

printf '%s\n' '== worktree snapshot =='
snapshot="$(python3 - <<'PY'
import hashlib
import json
import subprocess
from pathlib import Path

root = Path.cwd()
status = subprocess.check_output(
    ["git", "status", "--porcelain=v1", "--untracked-files=all"], text=True
)
paths = set()
for raw in subprocess.check_output(["git", "diff", "HEAD", "--name-only", "-z"]).split(b"\0"):
    if raw:
        paths.add(raw.decode())
for raw in subprocess.check_output(["git", "ls-files", "--others", "--exclude-standard", "-z"]).split(b"\0"):
    if raw:
        paths.add(raw.decode())

files = []
for name in sorted(paths):
    path = root / name
    digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "MISSING"
    files.append({"path": name, "sha256": digest})

payload = {
    "head": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
    "branch": subprocess.check_output(["git", "branch", "--show-current"], text=True).strip(),
    "status": status,
    "files": files,
}
encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
payload["surface_digest"] = hashlib.sha256(encoded).hexdigest()
print(json.dumps(payload, sort_keys=True))
PY
)"
printf '%s\n' "$snapshot" | python3 -c '
import json
import sys
data = json.load(sys.stdin)
print("surface_digest:", data["surface_digest"])
print("surface_files:", len(data["files"]))
'

if [[ "$mode" == "audit" ]]; then
  printf '%s\n' 'AUDIT COMPLETE: no files changed.'
  exit 0
fi

if [[ -z "$task" || -z "$base_sha" ]]; then
  printf '%s\n' 'FAIL: task and base SHA are required.' >&2
  exit 1
fi

if ! git cat-file -e "${base_sha}^{commit}" 2>/dev/null; then
  printf 'FAIL: base SHA is not a commit: %s\n' "$base_sha" >&2
  exit 1
fi

current_head="$(git rev-parse HEAD)"
base_full="$(git rev-parse "${base_sha}^{commit}")"
if [[ "$mode" == "preflight" ]]; then
  if [[ "$(git branch --show-current)" == "main" ]]; then
    printf '%s\n' 'FAIL: preflight requires a task branch, not main.' >&2
    exit 1
  fi
  if [[ "$base_full" != "$current_head" ]]; then
    printf '%s\n' 'FAIL: preflight base SHA must equal current HEAD.' >&2
    exit 1
  fi
  printf 'PREFLIGHT READY: %s at %s\n' "$task" "$base_sha"
  exit 0
fi

if [[ -z "$receipt" || -z "$report" || -z "$scope_file" ]]; then
  printf '%s\n' 'FAIL: final gate requires a cloud receipt, report, and scope file.' >&2
  exit 1
fi

receipt_abs="$(python3 -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).expanduser().resolve())' "$receipt")"
root_abs="$(python3 -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve())' "$ROOT")"
case "$receipt_abs" in
  "$root_abs"/*)
    printf '%s\n' 'FAIL: cloud receipts must be stored outside the repository.' >&2
    exit 1
    ;;
esac

if [[ "$(git branch --show-current)" == "main" ]]; then
  printf '%s\n' 'FAIL: final gate cannot approve work on main.' >&2
  exit 1
fi

run_tests=1
if [[ "$run_tests" -eq 1 ]]; then
  python_bin="$ROOT/.venv/bin/python"
  if [[ ! -x "$python_bin" ]]; then
    python_bin="$ROOT/backend/.venv/bin/python"
  fi
  if [[ ! -x "$python_bin" ]]; then
    printf '%s\n' 'FAIL: repository .venv runtime was not found.' >&2
    exit 1
  fi
  (
    cd "$ROOT/backend"
    "$python_bin" manage.py check
    DJANGO_ALLOW_TEST_DB=1 "$python_bin" -m pytest -q
    DJANGO_SETTINGS_MODULE=config.settings_test DJANGO_ALLOW_TEST_DB=1 \
      "$python_bin" manage.py makemigrations --check --dry-run
  )
fi

python3 - "$receipt" "$report" "$scope_file" "$task" "$base_full" "$snapshot" <<'PY'
import json
import re
import sys
from pathlib import Path

receipt_path, report_path, scope_path, task, base_sha, snapshot = sys.argv[1:]
receipt = json.loads(Path(receipt_path).read_text(encoding="utf-8"))
current = json.loads(snapshot)
scope = {
    line.strip()
    for line in Path(scope_path).read_text(encoding="utf-8").splitlines()
    if line.strip() and not line.lstrip().startswith("#")
}

errors = []
if receipt.get("schema") != 1:
    errors.append("receipt schema is not 1")
if receipt.get("decision") != "APPROVE":
    errors.append("cloud decision is not APPROVE")
if receipt.get("task") != task:
    errors.append("receipt task does not match")
if receipt.get("base_sha") != base_sha:
    errors.append("receipt base SHA does not match")
if receipt.get("reviewed_head") != current["head"]:
    errors.append("receipt reviewed HEAD does not match")
if receipt.get("branch") != current["branch"]:
    errors.append("receipt branch does not match")
if receipt.get("surface_digest") != current["surface_digest"]:
    errors.append("receipt worktree surface is stale")
if receipt.get("reviewer") != "barberos-opencode-worker":
    errors.append("receipt reviewer is invalid")
if not receipt.get("model"):
    errors.append("receipt model is missing")
if not receipt.get("reviewed_at"):
    errors.append("receipt timestamp is missing")
if not re.fullmatch(r"[0-9a-f]{64}", receipt.get("response_sha256", "")):
    errors.append("receipt response hash is missing or invalid")
if not Path(report_path).is_file():
    errors.append("durable report is missing")

receipt_files = {item.get("path"): item.get("sha256") for item in receipt.get("files", [])}
current_files = {item["path"]: item["sha256"] for item in current["files"]}
if receipt_files != current_files:
    errors.append("receipt file inventory does not match current worktree")
if set(current_files) != scope:
    errors.append("current worktree files do not exactly match the declared task scope")

if errors:
    for error in errors:
        print("FAIL:", error, file=sys.stderr)
    raise SystemExit(1)
print("FINAL REVIEW READY:", task)
PY
