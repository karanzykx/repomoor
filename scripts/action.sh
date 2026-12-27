#!/usr/bin/env bash
# The GitHub Action. Prepares the folders, then runs RepoMoor exactly once: that run prints the report
# and the annotations, and its exit status decides the job. Inputs arrive as environment variables.
set -euo pipefail

mode() { echo "mode=$1" >> "${GITHUB_OUTPUT:-/dev/null}"; }
stop() { mode failed; echo "::error::RepoMoor: $1"; exit 2; }
one_of() { # name, value, allowed...
  local name="$1" value="$2" option; shift 2
  for option in "$@"; do [ "$value" = "$option" ] && return; done
  stop "input '$name' must be one of: $*"
}
one_of compare "${INPUT_COMPARE:=true}" true false
one_of strict "${INPUT_STRICT:=true}" true false
one_of missing-base "${INPUT_MISSING_BASE:=report}" report fail
is_sha() { [[ "$1" =~ ^[0-9a-f]{40,64}$ ]]; }
python="$(command -v python3 || command -v python)" || stop "Python was not found"

# The project has to be a folder inside the workspace, after following links.
workspace="$(cd "${GITHUB_WORKSPACE:-.}" && pwd -P)"
project="$(cd "${INPUT_PATH:=.}" 2>/dev/null && pwd -P)" || stop "input 'path' is not a folder"
case "$project/" in "$workspace"/*) ;; *) stop "input 'path' must be inside the workspace" ;; esac

temp="$(mktemp -d)"
worktree=""
cleanup() {
  [ -z "$worktree" ] || git -C "$project" worktree remove --force "$worktree" >/dev/null 2>&1 || true
  rm -rf "$temp"
}
trap cleanup EXIT
quiet_git() { git -C "$project" "$@" >/dev/null 2>&1; }

command=(check)
folders=("$project")
how="full-check"
baseline=""
if [ "$INPUT_COMPARE" = true ] && [ -n "${BASE_SHA:-}" ]; then
  is_sha "$BASE_SHA" || stop "the pull request event has no valid base commit"
  base=""
  # The default checkout is GitHub's merge of the pull request into its target. Only trust that shape when
  # the second parent is the pull request's own head; then the first parent is the exact version before it.
  # Fetching with a depth would cut the history of a full clone, so only ever do it in a shallow one.
  shallow="$(git -C "$project" rev-parse --is-shallow-repository 2>/dev/null || true)"
  if [ "$shallow" = true ]; then quiet_git fetch --no-tags --depth=2 origin "$(git -C "$project" rev-parse HEAD)" || true; fi
  if [ -n "${HEAD_SHA:-}" ] && [ "$(git -C "$project" rev-parse --quiet --verify 'HEAD^2' || true)" = "$HEAD_SHA" ]; then
    base="$(git -C "$project" rev-parse 'HEAD^1')"
    baseline="the target branch at ${base:0:7}"
  else
    if ! quiet_git cat-file -e "$BASE_SHA^{commit}"; then
      if [ "$shallow" = true ]; then quiet_git fetch --no-tags --depth=1 origin "$BASE_SHA" || true; else quiet_git fetch --no-tags origin "$BASE_SHA" || true; fi
    fi
    # With another checkout, compare from where the branch started, so changes made on the target meanwhile are not blamed on it.
    fork="$(git -C "$project" merge-base "$BASE_SHA" HEAD 2>/dev/null || true)"
    if [ -z "$fork" ] && [ "$shallow" = true ] && quiet_git fetch --no-tags --deepen=300 origin "$BASE_SHA" "$(git -C "$project" rev-parse HEAD)"; then
      fork="$(git -C "$project" merge-base "$BASE_SHA" HEAD 2>/dev/null || true)"
    fi
    if [ -n "$fork" ]; then
      base="$fork"; baseline="the point where the branch started, ${base:0:7}"
    elif quiet_git cat-file -e "$BASE_SHA^{commit}"; then
      base="$BASE_SHA"; baseline="the target branch at ${base:0:7}, which may contain newer changes of its own"
    fi
  fi
  if [ -n "$base" ] && quiet_git worktree add --detach "$temp/before" "$base"; then
    worktree="$temp/before"
    top="$(cd "$(git -C "$project" rev-parse --show-toplevel)" && pwd -P)"
    inside="${project#"$top"}"
    # A folder that is new in this pull request, or a link that leaves the old version, counts as empty before.
    root="$(cd "$worktree" && pwd -P)"
    before="$(cd "$worktree$inside" 2>/dev/null && pwd -P)" || before=""
    case "$before/" in "$root"/*) ;; *) mkdir "$temp/empty"; before="$temp/empty" ;; esac
    command=(compare)
    folders=("$before" "$project")
    how="comparison"
  elif [ "$INPUT_MISSING_BASE" = fail ]; then
    mode comparison-unavailable
    echo "::error::RepoMoor could not get the version before this change, so nothing was compared. Set fetch-depth: 0 on actions/checkout, or missing-base: report."
    exit 3
  else
    how="full-check-instead-of-comparison"
    INPUT_STRICT=false # old problems cannot be told from new ones here
  fi
fi

options=()
[ -z "${INPUT_AGENTS:-}" ] || options+=("--agents=$INPUT_AGENTS")
[ "$INPUT_STRICT" = false ] || options+=(--strict)
token="$("$python" -c 'import secrets; print(secrets.token_hex(16))')"
status=0
output="$(cd "$workspace" && "$python" "$GITHUB_ACTION_PATH/repomoor.py" "${command[@]}" --ci "$token" ${options[@]+"${options[@]}"} -- "${folders[@]}")" || status=$?
printf '%s\n' "$output"
case "$output" in *"::$token::"*) mode "$how" ;; *) stop "the analysis did not finish (exit status $status)" ;; esac

report="${output#*"::stop-commands::$token"}"
report="${report%%"::$token::"*}"
{
  echo "### Agent instructions"
  case "$how" in
    comparison) echo "Compared with $baseline." ;;
    full-check-instead-of-comparison) echo "**The version before this change was not available. Nothing was compared.** This lists every problem in the project, old and new, and does not fail the job." ;;
  esac
  printf '~~~~~~~~~~text%s~~~~~~~~~~\n' "$report"
} >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
case "$how" in
  comparison) echo "RepoMoor compared this version with $baseline." ;;
  full-check-instead-of-comparison) echo "::warning::RepoMoor could not get the version before this change. It listed every problem instead of comparing, and does not fail the job." ;;
esac
exit "$status"
