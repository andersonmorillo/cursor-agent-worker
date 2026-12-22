---
name: pstack-ponytail
description: Opt-in poteto-mode-style router for pstack skills paired with ponytail's smallest-complete-change ladder and user-validation reports (visual before/after screenshots with red rectangular change highlights, automated and physical test runs, deterministic gates, and scored review). Runs inside any agent harness (Claude Code, Cursor, Codex, or solo) without delegating to headless Cursor workers. Use ONLY when the user explicitly asks for it (names pstack, ponytail, poteto-mode, a validation report, or trust gates); never auto-load on ordinary coding chats. Triages and routes work across pstack skills, validate changes, run trust gates, produce a visual user-validation report, or keep AI-generated code lean and verifiable.
---

# pstack + ponytail: Router & User Validation Reports (opt-in)

This skill serves two jobs at once:

1. **`poteto-mode` router** — triage every request, pick the matching playbook, route to the right `pstack` skills/principles (`$PSTACK/skills/<name>/SKILL.md` when installed, built-in table below when standalone), and enforce ponytail's smallest-complete-change ladder.
2. **User-validation report** — finish every change with a self-contained `report.html` (plus `report.md`) so the user can validate the work in one place: before/after screenshots with **red rectangles** marking UI changes, automated command results, **physical/manual test runs**, deterministic gates, scorecard, and defect encoding. Then self-check the full diff against the original request, list every change, and ask the user whether all of those changes are right. Wait for that answer before treating the work as done.

Build trust bottom-up, spending effort in the order of Lauren Tan's (poteto) **"All Code Is Slop (Except Mine)"** (`https://www.youtube.com/watch?v=O_zcc6Xl12g`):

1. **The code and garden** (architecture, API shape, boundaries). Agents imitate what they see; prune anti-patterns before adding new code.
2. **Deterministic validations** (types, lints, tests, dependency locks, no comments, no suppressions, no repo prose). Every repeated defect becomes a check, never a prompt note.
3. **Verification evidence and visual user report** (run the real thing on the matching surface, capture before/after screenshots with red-rectangle change boxes, record automated and physical test runs, gates, and scorecard). Review becomes reading evidence, not reading code line-by-line.
4. **Prose last** (this skill, briefs, evidence JSON, and reports live outside the target repo). Comments and repo docs are banned: prose drifts, hides workarounds, and replaces code comprehension.

This skill works with `pstack` (`poteto-mode`, playbooks, principles, and whatever subagent mechanism your harness provides — or solo). It does **not** launch `cursor-agent` workers or restrict models.

## Routing (`poteto-mode`)

On every request, classify the task shape first and load the matching `pstack` skills (if `pstack` is installed) before editing or validating. Record the route in `evidence.json` under `routing` so Section 0 of the report shows why each skill ran.

| Task shape | Playbook | `pstack` skills / principles to route | Required verification surface |
| --- | --- | --- | --- |
| UI / layout / visual change | UI Feature & Visual Proof | `poteto-mode`, `principle-laziness-protocol`, `principle-prove-it-works` | Before/after PNG screenshots per affected view/viewport (auto red rectangles) + browser/device physical test run |
| Bug fix | Root-Cause Bug Fix | `poteto-mode`, `principle-fix-root-causes`, `principle-test-behavior-not-implementation` | Regression test that fails before the fix + real-surface reproduction before/after |
| Feature / refactor | Minimal Complete Slice | `poteto-mode`, `principle-laziness-protocol`, `principle-subtract-before-you-add` | `Check:` tests + `Verify:` CLI/runtime/UI surface run |
| Review / PR / validation | Evidence-First Review | `poteto-mode`, `interrogate` (when large/contested) | `gates.py report` (`report.html` + `report.md`) + scorecard |
| Tool / library / stack comparison | Evidence-First Tool Comparison | `poteto-mode`, `principle-laziness-protocol`, `principle-prove-it-works` | Disposable same-task benchmark + measured metrics + visual renders/screenshots + standalone comparison report |
| Recurring defect across runs | Encode & Prune | `poteto-mode`, `correct`, `no-prose` | Higher-level type/lint/gate check + delete replaced prose |

If `pstack` is not installed, follow the same playbooks and principles directly from this skill and `vendor/ponytail/`.

## Ponytail Ladder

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
- **Check command**: `--check` (or brief `Check:`) must be provided and exit 0 (runtime duration and output tail are recorded).
- **Verify command** (optional): `--verify` (or brief `Verify:`) runs runtime, surface, property, or formal verification and must exit 0 (runtime duration and output tail are recorded).

`gates.py report` adds deterministic **garden and shape signals** (informational, not hard fails): file-role counts (`source`, `test`, `manifest`, `doc`, `other`), net line delta (`+A / -D`), `source-without-test`, `large-net-addition` (`>300` net lines), `manifest-changed`, `unscanned-files`, `binary-files`, and `no-verify-run`.

## 0. Load, isolate branch, and route (once per session)

```bash
GATES=<path-to-this-skill>/scripts/gates.py
PSTACK=$(python3 "$GATES" pstack)
git status --short
git branch --show-current
```

**Isolate every editing session in its own branch and linked worktree** so concurrent chat sessions never overwrite, stage, or commit each other's code:

- Before editing any file (skip for pure read-only questions/reviews), do **not** edit in the shared primary checkout and do **not** run `git checkout -b` / `git switch -c` there (switching branches in a shared checkout still collides with other sessions' uncommitted files).
- Create a dedicated branch and linked `git worktree` outside the primary repo directory from the current base commit (or reuse the existing worktree for the same task):

```bash
REPO_ROOT=$(git rev-parse --show-toplevel)
BASE_REF=$(git rev-parse HEAD)
SLUG=<short-task-slug>
BRANCH="agent/$SLUG"
WT="$(dirname "$REPO_ROOT")/.worktrees/$(basename "$REPO_ROOT")-$SLUG"
git worktree add -b "$BRANCH" "$WT" "$BASE_REF"
```

- Run all edits, tests, `gates.py` checks/reports, and commits inside `"$WT"` on `"$BRANCH"`. Never stash, reset, revert, or sweep (`git add -A` / `git add -u`) uncommitted changes in the primary checkout or in another session's worktree.
- Symlink or install ignored local dependencies/env files inside `"$WT"` only as needed (never commit secrets or `.env*` files).
- Skip creating a worktree only when the user explicitly asks to edit the current checkout directly; even then, check `git status --short` first and stage only files/hunks belonging to your task.
- When finishing, report the branch and worktree path (and base commit). Leave the branch/worktree intact until the user merges or integrates it, or remove it only after landing (`git worktree remove "$WT"`).

If `pstack` is installed, read `$PSTACK/skills/poteto-mode/SKILL.md`, the routed `$PSTACK/skills/<skill>/SKILL.md` and `$PSTACK/skills/principle-*/SKILL.md` files from the routing table above, and the harness guide under `$PSTACK/docs/harness/` (if present). Read `vendor/ponytail/AGENTS.md` beside this file. If `pstack` is not installed, this skill and its templates work standalone.

Where `pstack` suggests adding code comments, `AGENTS.md` lines, or docs in the repo, follow the no-prose rule above instead and push the rule into code or a gate.

## 1. Frame and garden check

Follow `poteto-mode`: restate the goal, pick the routed playbook and skills, walk the ponytail ladder (name skipped features/options in one line; at `ultra`, challenge any unrequired scope before writing code).

Open the 2-4 files you will imitate. If they hold the anti-pattern you want to avoid (swallowed errors, workarounds, comments excusing hacks), make the first slice **subtract before you add**: remove the pattern and encode a lint/check for it. If the repo has no Check that can fail, create one first.

For multi-slice work, split by disjoint file ownership (`Owns:`), sequence blocking shapes/cleanups first, and define:
- `Check:` — deterministic command whose exit 0 proves the slice compiles and passes tests.
- `Verify:` — real-surface command (CLI run, UI flow, property-based check, or formal model check) where applicable.
- `Views:` — affected UI routes/viewports to capture before and after as PNGs (when UI changes).
- `Physical:` — real-device, browser, or hardware manual checks to run and record.

## 2. Brief (when scoping or delegating)

Copy `templates/brief.md` into `<git-common-dir>/pstack-ponytail/briefs/<name>.md` (resolve `<git-common-dir>` with `COMMON=$(git rev-parse --git-common-dir)`; in a linked worktree `.git` is a file, not a directory) and fill in `Goal`, `Route`, `Branch`, `Worktree`, `Owns`, `Check`, `Verify`, `Views`, `Physical`, `Deps`, `Ladder`, `Data shape`, `Imitate`, and `Principles that apply`. Hand it to a `pstack` delegate (`poteto-agent` / harness subagent) or use it as your own contract.

## 3. Validate deterministically

Run `gates.py check` from inside your session worktree (`"$WT"`) before reading diffs or declaring success:

```bash
COMMON=$(git rev-parse --git-common-dir)
python3 "$GATES" check --brief "$COMMON/pstack-ponytail/briefs/<name>.md"
python3 "$GATES" check --base "$BASE_REF" --check "python3 -m unittest" --verify "./run-smoke.sh"
python3 "$GATES" check --base main --head my-branch --check "pytest" --json
```

If `GATE RED`, fix the failing gate first. Do not rationalize around a gate with comments or suppressions.

## 4. Collect visual and physical evidence (`evidence.json`)

Write `<git-common-dir>/pstack-ponytail/reports/<slug>/evidence.json` (outside the target repo) with the routing trace, before/after screenshot pairs, physical test run steps, review scorecard, and encoding rows:

```json
{
  "goal": "Warn admins 7 days before card expiry.",
  "routing": {
    "mode": "solo harness",
    "playbook": "UI Feature & Visual Proof",
    "skills": ["poteto-mode", "principle-laziness-protocol", "principle-prove-it-works"],
    "skipped": ["Snooze/dismiss persistence (YAGNI)"],
    "ladder": "full (rung 2: reused AlertBanner)"
  },
  "views": [
    {
      "id": "billing-desktop",
      "title": "/settings/billing",
      "viewport": "1280x720",
      "before": "before-billing.png",
      "after": "after-billing.png",
      "before_label": "BEFORE (main)",
      "after_label": "AFTER (feat)"
    }
  ],
  "physical_env": "Chrome 131 desktop + iPhone 15 Safari 18",
  "physical_tests": [
    {"step": "Open /settings/billing with expiring card", "result": "PASS", "evidence": "View 1"}
  ],
  "surface": "unit + Playwright E2E + physical mobile Safari",
  "measured": ["pytest exit 0", "before/after PNG diff on /settings/billing"],
  "inferred": ["O(1) pure date helper"],
  "not_verified": ["Live webhook timeout"],
  "shortcuts": ["Uses client UTC date; upgrade to server clock if skew matters"],
  "scorecard": {
    "dimensions": [
      {"name": "1. Correct", "score": 2, "note": "Month boundary covered"}
    ],
    "score": "16/16",
    "lean": "-0 lines possible",
    "verdict": "MERGE",
    "fix_list": []
  },
  "encoding": [
    {"defect": "Visual regression", "level": "test-gate", "rule": "e2e/billing.spec.ts", "status": "encoded"}
  ]
}
```

Image paths resolve relative to `evidence.json`. For PNG pairs, `gates.py` automatically computes pixel delta `%` and connected-component **red rectangle** bounding boxes using pure Python stdlib (`zlib` + `struct`, no Pillow required). Omit `boxes` for auto-detection, pass a `boxes` list (`x`, `y`, `w`, `h`, `type`, `label`, `note`, `file`) for explicit DOM annotations, or pass `"boxes": []` to suppress overlays.

## 5. Generate the validation report (`report.html` + `report.md`)

Generate a self-contained offline User Validation Report saved outside the working tree (default `<git-common-dir>/pstack-ponytail/reports/<slug>/report.md` and `report.html`):

```bash
python3 "$GATES" report --check "python3 -m unittest" --verify "./run-smoke.sh" --evidence "$COMMON/pstack-ponytail/reports/<slug>/evidence.json" --ponytail full
python3 "$GATES" report --head my-branch --base main --check "npm ci && npm test"
python3 "$GATES" report --head '#123' --check "npm ci && npm test" --json
```

`--out <path>` writes elsewhere (emitting matching `.md` and `.html` siblings). `--head '#123'` fetches `origin pull/123/head` into `refs/pstack-ponytail/pr-123` without touching local branches (uses `gh` only when installed to detect the PR base branch; otherwise falls back to `origin/HEAD`, `main`, or `master`).

Both `report.html` (embedded base64 screenshots, interactive tabs, Side-by-side / After / Before layout, toggleable red rectangles, clickable legend rows, automatic light/dark CSS, zero external CDNs) and `report.md` contain six sections:
0. **Routing (`poteto-mode`)** — playbook, mode, routed `pstack` skills, and ponytail ladder decision.
1. **Visual UI diff views** (HTML section 1; inside section 3 in Markdown) — before/after screenshots with red rectangles around changed regions, pixel delta `%`, and bbox table.
2. **Automated & physical test runs** (HTML section 2; Check/Verify + section 3 in Markdown) — exact commands, exit codes, durations, stdout/stderr tails, manual/physical verification steps, measured vs inferred vs not verified, shortcuts and limits.
3. **Deterministic validation gates & garden signals** — exact pass/FAIL table, role counts, net diffstat, and deterministic warnings.
4. **Review scorecard** — rubric sourced from `templates/pr-review.md` (scores 0-2 across 8 dimensions).
5. **Defect-to-check encoding** — table mapping every defect class to the highest code-level check that prevents it next time.

### Tool comparison report (no template required)

When comparing tools, libraries, or stacks before choosing one, produce a standalone comparison report outside the target repo (Markdown artifact or self-contained HTML — shape it freely to fit the candidates, no template file needed):

- **Same-task disposable benchmark:** install and run each candidate in a temporary scratch directory (e.g. `/tmp/...`) on the exact same realistic task so the target repo's manifests and lockfiles stay untouched.
- **Measured metrics over docs claims:** record real install/bundle/WASM size, cold-start and run times, output artifacts, license, and any real dependency, peer, or runtime errors encountered.
- **Visual proof:** capture screenshots or renders of the actual outputs side by side (same camera angle/viewport where applicable) and/or each tool's live workbench, and embed them in the report.
- **Clear verdict:** separate what was actually measured from what was only inspected/not tested, pick the winner against the repo's real constraints (ponytail ladder), and name the ceiling and upgrade path.

## 6. Review from evidence

Read the report first (`report.html` / `report.md`), then inspect the diff and its callers using `templates/pr-review.md` and `vendor/ponytail/review.md`. Confirm every red rectangle matches an intended UI change and no unintended region shifted. Order of importance: correct, safe, holds under load, root cause, tested, lean (ponytail ladder), self-explaining and in shape, fit.

For large or contested changes, run an independent read-only review pass (or `pstack` `interrogate` panel) with `templates/pr-review.md` filled in. Confirm every finding against the actual code: no concrete case, no lowered score.

Update `evidence.json` with section 4 (`scorecard`: `SCORE: n/16`, `LEAN: -N lines possible`, `VERDICT: MERGE | FIX | REJECT`, `fix_list`) and re-run `gates.py report` so `report.html` reflects the final verdict. A change is ready only at `GATE GREEN`, `VERDICT: MERGE`, and verified surface/visual evidence.

## 7. Encode every correction into code

For each defect class discovered in validation or review, push the fix to the highest level that stops recurrence (record it in section 5 of the report):

| Level | Example |
| --- | --- |
| architecture / API | remove the API that invites misuse; tighten module boundaries |
| type / lint / dep rule | add a type, lint rule, or manifest guard whose error names the fix |
| test / gate / verification | add a behavior test, visual diff check, property test, runtime check, or rule in `gates.py` |
| rubric / template | update `templates/pr-review.md` or `templates/brief.md` (never repo prose) |

Pair with `pstack`'s `correct` (recurring defects across sessions) and `no-prose` (delete repo prose once a check covers it).

## 8. Ask the user and confirm every change

Do not treat the task as done after the report. First self-check, then ask the user.

Self-check against the original request:
1. Re-read the request and the full diff (`git diff` plus untracked files).
2. List every changed file and the intended effect of that file.
3. Confirm each requested item appears in the diff, and that no extra file changed.
4. Confirm callers, tests, Check, and Verify still match the change.

Then ask the user, in the same reply as the report pointers:

- Show the change list (file + one-line effect).
- Ask exactly: **Are all of these changes right? Reply yes, or name what is wrong or missing.**
- Stop and wait for the answer. Do not merge, clean up the worktree, or start the next task until they reply.

If the user says yes, the change is confirmed. If they name a miss or a wrong change, fix it, re-run gates and the report, then ask the same question again.

## 9. Final reply

Keep it short and point the user straight to `report.html`: goal, routed playbook/skills, session branch and worktree path (plus base commit), net diffstat, `GATE` status, clickable `report.html` and `report.md` paths, visual view count and red boxes, `SCORE` / `VERDICT` / `LEAN`, automated + physical test summary (measured / inferred / not verified), shortcuts and limits, lessons encoded, the change list from section 8, and the confirmation question. End by waiting for the user's answer.

## Known limits

- `--head` validates committed state only; omit `--head` to validate the working tree (staged, unstaged, and untracked files).
- When `--head` is combined with `--check` or `--verify`, `gates.py` executes in a temporary detached worktree with no pre-installed dependencies; include install steps in `--check` (e.g. `npm ci && npm test`) or check out the prepared branch and run without `--head`.
- Auto red-rectangle diffing supports 8-bit non-interlaced PNGs (color types 0, 2, 3, 4, 6; max 25M pixels). JPEG/WebP/GIF or interlaced/16-bit PNGs still embed side-by-side with a note explaining that auto red-box diffing was skipped; supply explicit `boxes` in `evidence.json` if needed.
- Screenshot capture is performed by the target project's browser/UI tool (e.g., Playwright, Chromium, device capture), not by `gates.py`.
- Non-`package.json` dependency manifests are not package-diffed; passing `--deps` allows edits to them and logs a `manifest-changed` note in the report.
- Comment, suppression, and leftover gates are regexes over added lines of recognized extensions (unknown extensions appear under `unscanned-files` in the report). A `#` or `//` inside a string literal can trigger a false positive; fix the regex in `gates.py` when one repeats.
- Vendored or generated files carrying comments fail the comment gate; exclude them from edits or update `gates.py` intentionally.
- `vendor/ponytail/` is pinned (check `vendor/ponytail/SOURCE` against upstream when updating, and re-verify the comment override).
- If `pstack` is missing, `gates.py pstack` exits 1, reports note `not installed`, and routing + validation + report generation still work standalone.
