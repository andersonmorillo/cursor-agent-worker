---
name: pstack-ponytail
description: Combine pstack's poteto-mode with ponytail's smallest-complete-change ladder, focused on deterministic validations and evidence-based reports following Lauren Tan's "All Code Is Slop (Except Mine)" trust pyramid. Runs inside any agent harness (Claude Code, Cursor, Codex, or solo) without delegating to headless Cursor workers. Use when the user asks to validate changes, run trust gates, generate a PR or verification report, review with pstack and ponytail, or keep AI-generated code lean and verifiable.
---

# pstack + ponytail: Validations & Reports

Build trust bottom-up, spending effort in the order of Lauren Tan's (poteto) **"All Code Is Slop (Except Mine)"** (`https://www.youtube.com/watch?v=O_zcc6Xl12g`):

1. **The code and garden** (architecture, API shape, boundaries). Agents imitate what they see; prune anti-patterns before adding new code.
2. **Deterministic validations** (types, lints, tests, dependency locks, no comments, no suppressions, no repo prose). Every repeated defect becomes a check, never a prompt note.
3. **Verification evidence and reports** (run the real thing on the matching surface, collect machine-checked gates, signals, and a scored report). Review becomes reading evidence, not reading code line-by-line.
4. **Prose last** (this skill, briefs, and reports live outside the target repo). Comments and repo docs are banned: prose drifts, hides workarounds, and replaces code comprehension.

This skill works with `pstack` (`poteto-mode`, playbooks, principles, and whatever subagent mechanism your harness provides — or solo). It does **not** launch `cursor-agent` workers or restrict models.

**Ponytail** governs code size for every author and reviewer. Take the first rung that fully works:

1. Does it need to exist? (YAGNI — skip and name it in one line)
2. Already in this codebase? (reuse helper, util, type, or pattern)
3. Standard library or platform feature?
4. Already-installed dependency? (no new deps without explicit allowance)
5. One line a reader gets at a glance?
6. Only then: minimum new code, plus one small runnable check for non-trivial logic.

Lazy about the solution, never about reading callers/tests or cutting trust-boundary validation, data-loss handling, security, or accessibility. A pinned copy lives in `vendor/ponytail/` (`AGENTS.md`, `review.md`, `LICENSE`, `SOURCE`).

One override everywhere: ponytail normally permits one-line why comments and `shortcut:` comments; this setup bans both, plus lint/type suppressions and repo documentation. Record each deliberate shortcut, its ceiling, and its upgrade path in the validation report instead.

## What `scripts/gates.py` enforces

- **Scope** (optional, via `--owns` or brief `Owns:`): every changed file stays inside declared paths/globs.
- **No new dependencies** (ponytail rung 4): `package.json` is diffed by exact package name; other manifests fail unless explicitly allowed via `--deps` or brief `Deps:`.
- **No documentation in the repo**: rejects added or edited `.md`/`.mdc`/`.mdx`/`.rst`/`.adoc`/`.txt` files and `docs/`, `README`, `CHANGELOG`, `AGENTS`, `CLAUDE`, `NOTES`, `CONTRIBUTING`, `ADR`, `wiki` paths.
- **No comments added**: rejects line, trailing, block, doc, docstring, and `shortcut:` comments in added lines of recognized source languages (shebangs allowed).
- **No lint/type suppressions added**: rejects `eslint-disable`, `@ts-ignore`, `@ts-expect-error`, `@ts-nocheck`, `noqa`, `type: ignore`, `pylint: disable`, `nolint`, `#[allow(`, `rubocop:disable`, `biome-ignore`, `stylelint-disable`, `prettier-ignore`.
- **No leftovers added**: rejects `TODO`, `FIXME`, `XXX`, `HACK`, `console.log`/`debug`, `debugger`, `breakpoint()`, `dbg!`, `pdb.set_trace(`.
- **Check command**: `--check` (or brief `Check:`) must be provided and exit 0.
- **Verify command** (optional): `--verify` (or brief `Verify:`) runs runtime, surface, property, or formal verification and must exit 0.

`gates.py report` adds deterministic **garden and shape signals** (informational, not hard fails): file-role counts (`source`, `test`, `manifest`, `doc`, `other`), net line delta (`+A / -D`), `source-without-test`, `large-net-addition` (`>300` net lines), `manifest-changed`, `unscanned-files`, `binary-files`, and `no-verify-run`.

## 0. Load (once per session)

```bash
GATES=<path-to-this-skill>/scripts/gates.py
PSTACK=$(python3 "$GATES" pstack)
git status --short
```

If `pstack` is installed, read `$PSTACK/skills/poteto-mode/SKILL.md`, the relevant `$PSTACK/skills/principle-*/SKILL.md` files, and the harness guide under `$PSTACK/docs/harness/` (if present). Read `vendor/ponytail/AGENTS.md` beside this file. If `pstack` is not installed, this skill and its templates work standalone.

Where `pstack` suggests adding code comments, `AGENTS.md` lines, or docs in the repo, follow the no-prose rule above instead and push the rule into code or a gate.

## 1. Frame and garden check

Follow `poteto-mode`: restate the goal, pick the matching playbook, walk the ponytail ladder (name skipped features/options in one line; at `ultra`, challenge any unrequired scope before writing code).

Open the 2-4 files you will imitate. If they hold the anti-pattern you want to avoid (swallowed errors, workarounds, comments excusing hacks), make the first slice **subtract before you add**: remove the pattern and encode a lint/check for it. If the repo has no Check that can fail, create one first.

For multi-slice work, split by disjoint file ownership (`Owns:`), sequence blocking shapes/cleanups first, and define:
- `Check:` — deterministic command whose exit 0 proves the slice compiles and passes tests.
- `Verify:` — real-surface command (CLI run, UI flow, property-based check, or formal model check) where applicable.

## 2. Brief (when scoping or delegating)

Copy `templates/brief.md` into `<git-common-dir>/pstack-ponytail/briefs/<name>.md` (outside the working tree) and fill in `Goal`, `Owns`, `Check`, `Verify`, `Deps`, `Ladder`, `Data shape`, `Imitate`, and `Principles that apply`. Hand it to a `pstack` delegate (`poteto-agent` / harness subagent) or use it as your own contract.

## 3. Validate deterministically

Run `gates.py check` before reading diffs or declaring success:

```bash
python3 "$GATES" check --brief .git/pstack-ponytail/briefs/<name>.md
python3 "$GATES" check --base HEAD --check "python3 -m unittest" --verify "./run-smoke.sh"
python3 "$GATES" check --base main --head my-branch --check "pytest" --json
```

If `GATE RED`, fix the failing gate first. Do not rationalize around a gate with comments or suppressions.

## 4. Generate the validation report

Generate a self-contained Trust Pyramid report saved outside the working tree (default `<git-common-dir>/pstack-ponytail/reports/<slug>/report.md`):

```bash
python3 "$GATES" report --check "python3 -m unittest" --verify "./run-smoke.sh" --ponytail full
python3 "$GATES" report --head my-branch --base main --check "npm ci && npm test"
python3 "$GATES" report --head '#123' --check "npm ci && npm test" --json
```

`--out <path>` writes elsewhere. `--head '#123'` fetches `origin pull/123/head` into `refs/pstack-ponytail/pr-123` without touching local branches (uses `gh` only when installed to detect the PR base branch; otherwise falls back to `origin/HEAD`, `main`, or `master`).

The report contains five sections:
1. **Garden and shape signals** — role counts, net diffstat, and deterministic warnings.
2. **Deterministic validation gates** — exact pass/FAIL table, failure details, and Check/Verify tails.
3. **Verification evidence** — surface tested, measured vs inferred vs not verified, shortcuts and limits.
4. **Review scorecard** — rubric sourced from `templates/pr-review.md` (scores 0-2 across 8 dimensions).
5. **Defect-to-check encoding** — table mapping every defect class to the highest code-level check that prevents it next time.

## 5. Review from evidence

Read the report first (signals, gates, verification output), then inspect the diff and its callers using `templates/pr-review.md` and `vendor/ponytail/review.md`. Order of importance: correct, safe, holds under load, root cause, tested, lean (ponytail ladder), self-explaining and in shape, fit.

For large or contested changes, run an independent read-only review pass (or `pstack` `interrogate` panel) with `templates/pr-review.md` filled in. Confirm every finding against the actual code: no concrete case, no lowered score.

Fill in section 4 of the report (`SCORE: n/16`, `LEAN: -N lines possible`, `VERDICT: MERGE | FIX | REJECT`, `FIX LIST`) and section 3 (measured vs inferred vs not verified, shortcuts and limits). A change is ready only at `GATE GREEN`, `VERDICT: MERGE`, and verified surface evidence.

## 6. Encode every correction into code

For each defect class discovered in validation or review, push the fix to the highest level that stops recurrence (record it in section 5 of the report):

| Level | Example |
| --- | --- |
| architecture / API | remove the API that invites misuse; tighten module boundaries |
| type / lint / dep rule | add a type, lint rule, or manifest guard whose error names the fix |
| test / gate / verification | add a behavior test, property test, runtime check, or rule in `gates.py` |
| rubric / template | update `templates/pr-review.md` or `templates/brief.md` (never repo prose) |

Pair with `pstack`'s `correct` (recurring defects across sessions) and `no-prose` (delete repo prose once a check covers it).

## 7. Final reply

Keep it short: goal, net diffstat, `GATE` status, report path, `SCORE` / `VERDICT` / `LEAN`, verification evidence (measured / inferred / not verified), shortcuts and limits, and lessons encoded. Name any `pstack` principle or ponytail rung that changed a decision.

## Known limits

- `--head` validates committed state only; omit `--head` to validate the working tree (staged, unstaged, and untracked files).
- When `--head` is combined with `--check` or `--verify`, `gates.py` executes in a temporary detached worktree with no pre-installed dependencies; include install steps in `--check` (e.g. `npm ci && npm test`) or check out the prepared branch and run without `--head`.
- Non-`package.json` dependency manifests are not package-diffed; passing `--deps` allows edits to them and logs a `manifest-changed` note in the report.
- Comment, suppression, and leftover gates are regexes over added lines of recognized extensions (unknown extensions appear under `unscanned-files` in the report). A `#` or `//` inside a string literal can trigger a false positive; fix the regex in `gates.py` when one repeats.
- Vendored or generated files carrying comments fail the comment gate; exclude them from edits or update `gates.py` intentionally.
- `vendor/ponytail/` is pinned (check `vendor/ponytail/SOURCE` against upstream when updating, and re-verify the comment override).
- If `pstack` is missing, `gates.py pstack` exits 1, reports note `not installed`, and validation/report generation still work normally.
