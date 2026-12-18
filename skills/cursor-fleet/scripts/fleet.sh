#!/usr/bin/env bash
# Run Cursor agents headless from Claude Code, one git worktree each. See ../SKILL.md.
#   fleet.sh pstack                               print the pstack root this machine has (newest version)
#   fleet.sh start  <name> <brief-file> [model]   launch a writer in the background
#   fleet.sh fix    <name> <feedback-file>        resume that same Cursor session with review feedback
#   fleet.sh status                               one line per worker
#   fleet.sh result <name>                        Cursor's last reply, cost, and what changed since the base
#   fleet.sh check  <name> [-- <command>]         deterministic gates: scope, comments, docs, leftovers, Check
#   fleet.sh diff   <name> [path...]              the full diff against the base (tracked and new files)
#   fleet.sh wait   <name>...                     block until the workers finish
#   fleet.sh ask    <model> <dir> <prompt-file>   one read-only Cursor pass (investigation, review), waits
#   fleet.sh pr     <ref|#N> [base] [-- <command>] evaluate one PR: gates + a scored Cursor review
# State lives in <repo>/.git/cursor-fleet/ (never in the working tree).
# FLEET_SANDBOX=enabled|disabled passes --sandbox to Cursor; FLEET_BASE=<ref> starts workers from that ref.
# FLEET_PONYTAIL=lite|full|ultra sets the workers' ponytail level; FLEET_DEPS allows new packages in a pr check.
set -euo pipefail

# The only models this setup may run. No paid models: edit this line to change the policy, not an env var.
MODELS="grok-4.7-high grok-4.7-high-fast composer-2.5"
DEFAULT_MODEL=grok-4.7-high
here=$(cd "$(dirname "$0")" && pwd)
ponytail=$(cd "$here/../vendor/ponytail" && pwd)  # pinned copy; see vendor/ponytail/SOURCE
noise=':!graft'  # a Cursor hook of this machine writes graft/ into every worktree

need() { [ -n "${1:-}" ] || { sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }; }
allowed() { case " $MODELS " in *" $1 "*) ;; *) echo "model '$1' is not allowed; use one of: $MODELS" >&2; exit 1 ;; esac; }

pstack_root() {  # newest installed pstack, Claude Code copy or Cursor copy
  local f
  f=$(ls -d "$HOME"/.claude/plugins/cache/*/pstack/*/skills/poteto-mode/worker.md \
            "$HOME"/.cursor/plugins/cache/*/pstack/*/skills/poteto-mode/worker.md 2>/dev/null \
      | sort -V | tail -1)
  [ -n "$f" ] && echo "${f%/skills/poteto-mode/worker.md}"
}

if [ "${1:-}" = pstack ]; then pstack_root || { echo "pstack not installed" >&2; exit 1; }; exit 0; fi

repo=$(git rev-parse --show-toplevel)
root=$(cd "$(git rev-parse --git-common-dir)" && pwd)/cursor-fleet

meta() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get(sys.argv[2], ""))' "$root/$1/meta.json" "$2"; }
field() { sed -n "s/^$2:[[:space:]]*//p" "$root/$1/brief.md" | head -1; }  # a "Key: value" line of the brief
reply() { python3 - "$1" <<'PY'
import json, sys
try:  # Cursor prints a "Using worktree:" line before the JSON result
    d = json.loads(next(l for l in reversed(open(sys.argv[1]).read().splitlines()) if l.startswith("{")))
except (OSError, ValueError, StopIteration):
    sys.exit("no result JSON in " + sys.argv[1])
u = d.get("usage", {})
print(f"{d.get('subtype')} error={d.get('is_error')} {d.get('duration_ms', 0) // 1000}s in={u.get('inputTokens')} out={u.get('outputTokens')}")
text = d.get("result", "").splitlines()
print("\n".join(text[-40:]))  # the end is the report; keep the cost of reading it bounded
PY
}
ask() {  # ask <model> <dir> <prompt-file> <out-json>: read-only, synchronous
  allowed "$1"
  cursor-agent -p --mode ask --trust --model "$1" --workspace "$2" --output-format json "$(cat "$3")" > "$4" </dev/null
}

run() {  # run <name> <round> <prompt-file> [--resume <id>]
  local name=$1 round=$2 prompt=$3; shift 3
  local dir=$root/$name model sandbox=()
  model=$(meta "$name" model)
  [ -n "${FLEET_SANDBOX:-}" ] && sandbox=(--sandbox "$FLEET_SANDBOX")
  echo running > "$dir/state"
  cd "$repo"
  # Detached (setsid) so the worker outlives this shell; its exit code decides the state file.
  setsid bash -c 'out=$1; err=$2; st=$3; shift 3
    if cursor-agent "$@" > "$out" 2> "$err"; then echo done > "$st"; else echo failed > "$st"; fi' _ \
    "$dir/out.$round.json" "$dir/err.$round.log" "$dir/state" \
    -p --force --trust --model "$model" "${sandbox[@]}" --output-format json "$@" "$(cat "$prompt")" </dev/null >/dev/null 2>&1 &
}

case "${1:-}" in
start)
  need "${2:-}"; need "${3:-}"; name=$2; brief=$3; model=${4:-$DEFAULT_MODEL}; allowed "$model"
  dir=$root/$name; [ ! -e "$dir" ] || { echo "worker $name already exists; pick another name" >&2; exit 1; }
  grep -q '^Owns:' "$brief" || { echo "$brief has no 'Owns:' line; check cannot gate scope without it" >&2; exit 1; }
  mkdir -p "$dir"; cp "$brief" "$dir/brief.md"
  base=$(git rev-parse "${FLEET_BASE:-HEAD}")  # FLEET_BASE: a ref the workers start from (e.g. a snapshot of uncommitted work)
  python3 - "$dir/meta.json" "$name" "$model" "$base" "$HOME/.cursor/worktrees/$(basename "$repo")/$name" <<'PY'
import json, sys
json.dump(dict(zip(("name", "model", "base", "worktree"), sys.argv[2:])), open(sys.argv[1], "w"))
PY
  # pstack's and ponytail's rules reach a worker only through its kickoff, so the first lines point at them.
  ps=$(pstack_root || true)
  {
    [ -n "$ps" ] && printf 'Read %s/skills/poteto-mode/worker.md before anything else.\n' "$ps"
    printf 'Then read %s/AGENTS.md and work by it (ponytail, level %s), with one override: no code comments at all, %s\n\n' \
      "$ponytail" "${FLEET_PONYTAIL:-full}" "not even one-line why or 'shortcut:' comments. Put each shortcut and its limit in your report's Skipped line."
    cat "$brief"
  } > "$dir/kickoff.md"
  echo 1 > "$dir/round"
  run "$name" 1 "$dir/kickoff.md" --worktree "$name" --worktree-base "$base"
  echo "started $name ($model) base ${base:0:8}${ps:+ with pstack worker rules}" ;;
fix)
  need "${2:-}"; need "${3:-}"; name=$2; dir=$root/$name
  [ "$(cat "$dir/state")" != running ] || { echo "$name is still running" >&2; exit 1; }
  sid=$(python3 -c 'import json,sys; print(json.loads(next(l for l in reversed(open(sys.argv[1]).read().splitlines()) if l.startswith("{")))["session_id"])' "$dir/out.$(cat "$dir/round").json")
  round=$(( $(cat "$dir/round") + 1 )); echo "$round" > "$dir/round"; cp "$3" "$dir/feedback.$round.md"
  run "$name" "$round" "$dir/feedback.$round.md" --resume "$sid" --workspace "$(meta "$name" worktree)"
  echo "resumed $name, round $round" ;;
status)
  for d in "$root"/*/; do
    [ -f "$d/meta.json" ] || continue; n=$(basename "$d")
    echo "$n  $(cat "$d/state")  round $(cat "$d/round")  model $(meta "$n" model)"
  done ;;
result)
  need "${2:-}"; name=$2; dir=$root/$name; wt=$(meta "$name" worktree); base=$(meta "$name" base)
  reply "$dir/out.$(cat "$dir/round").json"
  echo "--- changed since base ${base:0:8} in $wt"
  git -C "$wt" diff --stat "$base" -- . "$noise" | tail -20
  git -C "$wt" ls-files -o --exclude-standard -- . "$noise" | sed 's/^/new: /' ;;
check)
  need "${2:-}"; name=$2; shift 2; [ "${1:-}" = -- ] && shift
  read -r -a owns <<< "$(field "$name" Owns)"
  DEPS=$(field "$name" Deps) python3 "$here/gates.py" "$(meta "$name" worktree)" "$(meta "$name" base)" "${*:-$(field "$name" Check)}" "${owns[@]}" ;;
diff)
  need "${2:-}"; name=$2; wt=$(meta "$name" worktree); base=$(meta "$name" base); shift 2
  git -C "$wt" diff "$base" -- "${@:-.}" "$noise"
  for f in $(git -C "$wt" ls-files -o --exclude-standard -- "${@:-.}" "$noise"); do
    git -C "$wt" diff --no-index /dev/null "$wt/$f" | sed "s|$wt/||" || true
  done ;;
wait)
  shift; need "${1:-}"
  for n in "$@"; do while [ "$(cat "$root/$n/state")" = running ]; do sleep 3; done; done
  for n in "$@"; do echo "$n $(cat "$root/$n/state")"; done ;;
ask)
  need "${2:-}"; need "${3:-}"; need "${4:-}"; mkdir -p "$root/ask"
  out=$root/ask/$(date +%s).json; ask "$2" "$3" "$4" "$out"; reply "$out" ;;
pr)
  need "${2:-}"; head=$2; shift 2
  base=""; [ -n "${1:-}" ] && [ "$1" != -- ] && { base=$1; shift; }
  [ "${1:-}" = -- ] && shift; cmd=${*:-${FLEET_CHECK:-}}
  num=${head#\#}
  if [[ $num =~ ^[0-9]+$ ]]; then  # a GitHub PR number: fetch its head without touching any branch
    git fetch -q origin "pull/$num/head:refs/fleet/pr-$num"; head=refs/fleet/pr-$num
    [ -n "$base" ] || base=origin/$(gh pr view "$num" --json baseRefName -q .baseRefName 2>/dev/null || echo main)
  fi
  if [ -z "$base" ]; then
    base=$(git symbolic-ref -q --short refs/remotes/origin/HEAD || true)
    for b in main master; do [ -n "$base" ] || ! git rev-parse -q --verify "$b" >/dev/null || base=$b; done
  fi
  mb=$(git merge-base "$base" "$head"); slug=$(echo "$head" | sed 's/[^A-Za-z0-9._-]/-/g')
  dir=$root/pr/$slug; wt=$dir/wt; mkdir -p "$dir"
  git worktree remove --force "$wt" 2>/dev/null || true
  git worktree add -q --detach "$wt" "$head"
  trap 'git -C "$repo" worktree remove --force "$wt" 2>/dev/null || true' EXIT
  gate=0; DEPS=${FLEET_DEPS:-} python3 "$here/gates.py" "$wt" "$mb" "$cmd" > "$dir/gates.txt" || gate=1
  python3 - "$here/../templates/pr-review.md" "$dir/prompt.md" "$mb" "$(git rev-list --count "$mb..$head")" \
    "$(git diff --name-only "$mb" "$head" | wc -l)" "$dir/gates.txt" "$ponytail" \
    "$(git diff --src-prefix=a/ --dst-prefix=b/ "$mb" "$head" -- . "$noise" | head -3000)" <<'PY'
import sys
t, out, base, commits, files, gates, ponytail, diff = sys.argv[1:]
open(out, "w").write(open(t).read().replace("{BASE}", base).replace("{COMMITS}", commits)
                     .replace("{FILES}", files).replace("{GATES}", open(gates).read())
                     .replace("{PONYTAIL}", ponytail).replace("{DIFF}", diff))
PY
  model=${FLEET_PR_MODEL:-$DEFAULT_MODEL}
  ask "$model" "$wt" "$dir/prompt.md" "$dir/review.json"
  { echo "# PR quality: $head vs $base (merge-base ${mb:0:8}), reviewer $model"; echo; cat "$dir/gates.txt"; echo; reply "$dir/review.json"; } > "$dir/report.md"
  cat "$dir/report.md"; echo; echo "report: $dir/report.md"
  verdict=$(sed -n 's/^VERDICT:[[:space:]]*//p' "$dir/report.md" | tail -1)
  [ "$gate" = 0 ] && [ "$verdict" = MERGE ] ;;
*) need "" ;;
esac
