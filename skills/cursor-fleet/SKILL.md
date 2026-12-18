---
name: cursor-fleet
description: Work in pstack's poteto-mode plus ponytail's smallest-complete-change ladder, with Claude as the lead and headless Cursor agents (grok-4.7-high, or composer-2.5 for mechanical work) as the writers, one git worktree each, so Claude's usage goes to framing, gating, reviewing and encoding lessons, never to typing code. Every PR gets a quality evaluation. Use when the user says "use cursor", "cursor fleet", "cursor agents", "delegate to cursor", "poteto mode with cursor", "save my Claude session", "evaluate this PR", or wants several coding tasks done in parallel at high quality without burning Claude usage.
---

# Cursor fleet

Claude leads, Cursor writes. This is pstack's `poteto-mode` with one change: every delegate that a playbook
would hand to a `poteto-agent` is a Cursor worker started by `fleet.sh`. Claude never writes product code
(except one small fix after Cursor failed twice on it) and never reads a Cursor transcript.

The thesis comes from poteto's "All Code Is Slop (Except Mine)": speed without slop is a question of
**trust**, and trust is built bottom-up, spending effort in this order:

1. **The code itself** (architecture, API shape, directory boundaries). Workers copy what they see. Clean
   code in, clean code out. A workaround in the repo is a pattern the next worker repeats.
2. **Deterministic checks** (types, lints, tests, dependency rules). They make the right thing the default
   and remove a review item for good.
3. **Verification** (run the real thing; score every PR). Review becomes reading evidence, not reading code.

Prose is not a level here. Comments are banned and no documentation is written into the repo: agents
justify workarounds in prose, prose goes stale, and an agent that must read the code to understand it reads
the truth. The only prose is this skill and each worker's brief, both outside the repo.

Every correction Claude makes is pushed into code (step 8). Scale the fleet only when the inner loop is
good: if one worker needs three rounds, ten workers make ten times the slop.

**Ponytail** is the code-size discipline for everyone in the run: lead, workers and the PR reviewer. Before
any code is written, take the first rung that fully works: (1) does it need to exist, (2) already in this
codebase, (3) stdlib or platform, (4) an installed dependency, (5) one line, (6) only then the minimum new
code, plus one small test when it has logic. Lazy about the solution, never about reading the code or
about callers and tests the change breaks. Never cut validation at trust boundaries, data-loss handling,
security or accessibility. A pinned copy lives in `vendor/ponytail/` (`AGENTS.md` is the rule,
`review.md` is ponytail-review, `SOURCE` names the commit). It agrees with pstack's Laziness Protocol and
Subtract Before You Add, and is stricter on reuse and dependencies. One override everywhere: ponytail
allows one-line why comments and `shortcut:` comments; this setup bans both, and a shortcut and its limit
go into the worker's report instead.

## Rules this setup enforces

- **Models**: `grok-4.7-high` (or `grok-4.7-high-fast`) for code, review and design; `composer-2.5` for
  mechanical edits, swarm workers and verification. Nothing else, no paid models. `fleet.sh` refuses any
  other model (`MODELS` at the top of the script) and never runs `auto`.
- **No comments**: no line, trailing, block or doc comments, docstrings, or lint-disable / type-ignore
  comments in added code. `check` and `pr` fail on them.
- **No docs in the repo**: no new or edited README, docs/, notes, ADRs, AGENTS.md, CHANGELOG or .md/.txt
  files. `check` and `pr` fail on them. Workers understand the code by reading it.
- **No new dependencies** unless the lead allows them by name in the brief's `Deps:` line (`FLEET_DEPS` for
  `pr`). Any other change to a dependency manifest fails `check` and `pr` (ponytail rung 4).
- **Ponytail in every worker**: `fleet.sh start` puts the ponytail rule (`vendor/ponytail/AGENTS.md`, with the
  comment override) in every kickoff. `FLEET_PONYTAIL=lite|full|ultra` sets the level; `full` by default.
- **Every PR is evaluated** with `fleet.sh pr` (step 9) before it is opened, merged or handed to the user.

## 0. Load, once per session

```bash
FLEET=~/.claude/skills/cursor-fleet/scripts/fleet.sh
PSTACK=$($FLEET pstack)      # newest installed pstack; empty = not installed (see Known limits)
cursor-agent status          # must say "Logged in"
git status --short           # workers start from HEAD: commit, or snapshot (Known limits)
```

Read `$PSTACK/skills/poteto-mode/SKILL.md` in full, `$PSTACK/docs/harness/claude-code.md` (it maps Cursor
names to Claude Code), and `vendor/ponytail/AGENTS.md` beside this file. Use `Read` for pstack skills: the `Skill` tool refuses most of them. Read each
`$PSTACK/skills/principle-*/SKILL.md` you apply, as poteto-mode requires. Where pstack names a model, use
the model rule above instead. Where pstack says to write docs, an AGENTS.md line or a code comment, don't.

`fleet.sh` runs from inside the target repo. Workers run with `--force`: any shell command, no prompts. A
worktree isolates files, not the machine. `FLEET_SANDBOX=enabled` for untrusted work.

## 1. Playbook

Follow poteto-mode: restate the goal and the smallest change that meets it (walk the ponytail ladder here,
and name each feature or option you skip in one line; at `ultra`, push back on any part the need does not
justify before building), match a playbook in
`$PSTACK/skills/poteto-mode/playbooks/`, and copy its steps into the task list. Then split each step:

| Claude does (judgment) | Cursor does (volume) |
| --- | --- |
| trace the subsystem, `architect`, name the data shape | implementation slices (grok) |
| frame slices, write briefs and feedback | tests, codemods, the lever a step asks for |
| read gate output, PR scorecards, diffs | repro scripts, instrumentation, verification runs (composer) |
| decide what is real in a review | read-only review passes and PR evaluations (grok) |
| encode lessons (step 8), integrate, report | the lint, type or test that encodes a lesson |

Read-only work (investigation, a question about the code) needs no worktree. Write the question to a
file and run `$FLEET ask grok-4.7-high <repo> question.md`; it answers with file:line citations.

## 2. Garden check (before any fan-out)

Open the 2-4 files each worker will imitate. If they hold the anti-pattern you are about to forbid
(timers patching a design conflict, swallowed errors, comments excusing a hack), the first slice is
**subtract before you add**: one worker cleans the pattern out, and adds a lint for it if the repo has a
linter. Fan out on the clean base. If the repo has no Check that can fail (no test or type command),
the first slice creates one.

## 3. Frame

Write the throughput checkpoint from poteto-mode's Feature playbook, one line each, `n/a: <reason>` allowed:
**blocking first steps** (types, shared shapes, the cleanup above) run before fan-out; **independent
workstreams** are slices on disjoint files; **shared mutable state** is split, never shared (two workers
never own the same file); **smallest safe decomposition** (1 worker for one coherent change, 2-4 for
independent slices; more workers is more review, and review is the Claude cost).

Write the done predicate: the command whose exit 0 means the whole job is done.

| pstack role | Cursor model |
| --- | --- |
| code delegate (feature, refactor, bug fix, perf), design, review, PR evaluation | `grok-4.7-high`; `grok-4.7-high-fast` when speed matters more than depth |
| mechanical edits, swarm workers, verification runs | `composer-2.5` |
| panel (`interrogate`, `arena` judges) | two seats: `grok-4.7-high` and `composer-2.5` on the same prompt |

## 4. Brief

Copy `templates/brief.md` (beside this file) per worker into `.git/cursor-fleet-briefs/<name>.md` (outside
the working tree) and fill it in, under ~60 lines. `Owns:` and `Check:` are read by `fleet.sh check`, so
they must be exact. Fill `Deps:` (`none` unless you allow a package) and `Ladder:` (your rung for the slice:
what to skip, which helper or stdlib feature to reuse). Workers search less when the lead already found the
helper. `fleet.sh start` refuses a brief with no `Owns:` line and puts two lines above the brief: read
`$PSTACK/skills/poteto-mode/worker.md`, then work by `vendor/ponytail/AGENTS.md` with the comment override.
So the worker gets pstack's operator rules and ponytail without Claude retyping them. Name the 2-4 principle skills that matter and their
absolute paths; the worker reads them itself.

## 5. Launch

```bash
$FLEET start api .git/cursor-fleet-briefs/api.md grok-4.7-high   # returns at once
$FLEET start ui  .git/cursor-fleet-briefs/ui.md  composer-2.5
$FLEET wait api ui        # run in the background when long; you are notified when it exits
```

## 6. Gate (deterministic, before Claude reads any code)

```bash
$FLEET check api          # scope vs Owns, no comments, no docs, no leftovers, graft/, the Check command
$FLEET result api         # the worker's own report and diffstat (claims, not evidence)
```

`GATE RED`: send the failing lines back as feedback (step 7) without reading the diff. Then run the
verification the playbook asks for on the real surface (a `composer-2.5` worker can drive it; pstack
`create-verification-skill`, `control-ui`/`control-cli` where installed). "Inconclusive" or wrong surface
is not a pass.

## 7. Review and correct (the Claude work)

Evidence first (gate output, verification output), then the diff: `$FLEET diff api [file]`. Review in
ponytail-review's order (correct, safe, holds under load, tested, fast, lean), each finding with a concrete
case: fit to the brief and nothing more; root cause, not a guard; the ladder rung the worker reported is
the one that holds (no reimplemented helper, no hand-built stdlib feature); the named data shape, not scattered
conditionals; names and structure that read without comments; tests that would fail if the behavior broke;
untrusted input checked at the boundary only.

For a big or contested diff, run pstack `interrogate` with the two panel seats as `$FLEET ask` passes on the
worker's worktree, and keep only findings a run proves. Claude judges, Cursor hunts.

Feedback goes to the **same** session (it keeps its context), one entry per defect:

```
Review round N. Fix exactly these, change nothing else:
1. src/api.ts:42: <defect>. <why it matters>. Do instead: <specific change>.
Then rerun Check and report in the same format.
```

```bash
$FLEET fix api .git/cursor-fleet-briefs/api.fix2.md && $FLEET wait api && $FLEET check api
```

At most **3 rounds**. Still red or wrong in shape after round 3: a fresh worker with the original brief, every
directive since and what you learned (poteto-mode: fresh subagents by default), or one small fix by Claude.
Say which. Approval = `GATE GREEN` + verification evidence + diff reviewed. Never "looks good".

## 8. Encode (turn each correction into code)

For every defect class you sent back this run, pick the highest level that stops it for good, and give that
fix to a Cursor worker as its own slice:

| level | example |
| --- | --- |
| architecture / API | delete the API that invites the misuse, move code so the wrong import is impossible |
| type, lint, dependency rule | a lint whose error message names the root-cause fix |
| test or verification | a behavior test, a property test, a new check in `gates.py` or the PR rubric |

A class that fits none of these goes into the brief template or the PR rubric of this skill, never into the
repo. pstack `correct` finds repeat classes across sessions; `no-prose` removes repo prose a check now covers.
Report each pairing: defect class, level, the file that enforces it.

## 9. Integrate, evaluate each PR, prove

Merge worker branches one at a time into an integration branch (`git merge --no-ff <worker>`), Check after
each. A conflict is a framing error; report it. Run the done predicate and the real feature
(`principle-prove-it-works`).

**Every PR gets a quality evaluation**, whether a worker or a person wrote it:

```bash
$FLEET pr <branch>            [base] -- <check command>   # a local branch, before the PR is opened
$FLEET pr '#123'              -- <check command>           # an open GitHub PR, fetched without touching branches
```

It checks out the PR head in a throwaway worktree, runs the same gates as `check` (no scope gate), then
has `grok-4.7-high` review it by ponytail-review's method (it reads the callers, not only the diff) and score
it against `templates/pr-review.md`: correct, safe, holds under load, root cause, tested, lean (the ladder),
self-explaining and in shape, fit. Each is 0-2 with file:line and a concrete case. It ends in
`SCORE: n/16`, `LEAN: -N lines possible`, `VERDICT: MERGE | FIX | REJECT` and a fix list. Exit 0 only for `GATE GREEN` and `VERDICT: MERGE`. The report is saved in
`.git/cursor-fleet/pr/<ref>/report.md`.

Claude reads the scorecard, confirms each fix-list item in the diff (the reviewer's findings are leads),
and sends real ones back to the worker as a fix round. A PR is ready only at `GATE GREEN`, `MERGE`, and
Claude's own check. Put the score and verdict in the PR's `## Verification` section.

Never push, force-push, open a PR or delete branches unless the user asked; when they ask, follow pstack's
Opening a PR playbook. Worktrees stay until the user asks to clean up.

## 10. Report

poteto-mode's reply style, short: the goal; per worker what it did and its rounds; gates, verification and
PR scores with results (measured / inferred / guess); the lessons encoded in step 8; what is not verified;
branches to look at. Name each principle that changed a decision.

## Token discipline (the point of this skill)

- Never `cat` out.json, logs or whole files. `check`, `result`, `pr`, `diff --stat`, then per-file diffs.
- Briefs and feedback are the only long text Claude writes. One clear brief beats many small ones.
- Summarize worker reports and scorecards; never paste them.

## Known limits

- Workers see committed state only. To give them uncommitted work, snapshot without touching your branch
  (temporary `GIT_INDEX_FILE`, `git add -A`, `write-tree`, `commit-tree`, `git branch fleet/base-DATE`) and
  start with `FLEET_BASE=fleet/base-DATE`.
- `pr` runs the Check command in a fresh worktree with no installed dependencies. Make the command install
  what it needs (`npm ci && npm test`), or `cd` to a prepared worktree and run the gates there.
- Ponytail is pinned, not live. To update, compare `vendor/ponytail/SOURCE` with upstream and copy the newer
  `AGENTS.md`, `skills/ponytail-review/SKILL.md` (as `review.md`) and `LICENSE`, then rewrite `SOURCE`.
  Recheck that the comment override still covers what upstream allows.
- No pstack installed: everything above still works; the worker gets no `worker.md` line, and Claude applies
  the brief's standard alone. Install with `/plugin install pstack@cursor-plugins`.
- The comment and docs gates are regexes over added lines and file paths, not parsers. A false hit (a `#`
  inside a string) costs one fix round; fix the regex in `gates.py` when one repeats.
- Generated files that legitimately carry comments (vendored code, lockfiles) fail the gate; keep them out
  of worker slices.
- This machine's Cursor writes `graft/` into each worktree; the gates fail if it is committed.
- `--force` means no approval prompts; the brief's hard stops and `FLEET_SANDBOX` are the only guards.
- Resuming needs the `session_id` from the last round; a worker that failed before replying gets a fresh start.
- Cursor reports tokens, not dollars.
