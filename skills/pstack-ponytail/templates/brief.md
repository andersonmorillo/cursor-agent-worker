Goal: <one sentence: what exists when this is done, and why the user wants it>
Route: <poteto-mode playbook and pstack skills routed for this task>
Branch: <dedicated session branch, e.g. agent/<slug>; never edit a shared primary checkout>
Worktree: <linked git worktree path outside the primary checkout, e.g. ../<repo>-<slug> or ../.worktrees/<repo>-<slug>>
Owns: <space-separated paths, dirs or globs this change may touch; nothing else>
Check: <one shell command run from the repo root whose exit 0 proves tests/types/build pass>
Verify: <optional shell command for runtime, surface, property, or formal verification>
Views: <UI routes/viewports to capture before and after as PNGs, or none>
Physical: <real-device, browser, or manual test steps to execute and record, or none>
Deps: none   <or exact new packages allowed; any other manifest change fails gates.py>
Ladder: <ponytail ladder decision: what is skipped, which existing helper, stdlib, or platform feature to reuse>

Data shape: <types, schema, or signatures chosen before coding>
Imitate: <2-4 existing files whose clean structure to copy (not their workarounds)>
Understand the code by reading callers, types, and tests. Do not write notes, summaries, or docs into the repo.
If pstack is installed, read <pstack>/skills/principle-<name>/SKILL.md for each principle below.
Also follow <skill-root>/vendor/ponytail/AGENTS.md with the no-comment, no-suppression, no-repo-docs override.

Principles that apply: <pick 2-4, e.g. laziness-protocol, subtract-before-you-add, fix-root-causes, test-behavior-not-implementation, prove-it-works>

Standard:
- Work inside your dedicated `Branch` and `Worktree`. Never switch branches, stash, reset, revert, or sweep (`git add -A` / `git add -u`) uncommitted changes belonging to another session in the primary checkout.
- List every place the change must reach before editing: callers, tests, fixtures, config, exports.
- Smallest complete change: skip speculative needs, reuse codebase, stdlib/platform, installed deps, one line, then minimum new code.
- Never cut trust-boundary validation, data-loss handling, security, or accessibility.
- Fix root causes once in shared code. No guard, retry, timer, or special case hiding a symptom. If the right fix is outside Owns, report BLOCKED with what needs changing.
- No comments of any kind (line, trailing, block, doc, docstring, or `shortcut:` comments).
- No lint/type suppressions (`eslint-disable`, `@ts-ignore`, `@ts-expect-error`, `noqa`, `type: ignore`, `nolint`, `#[allow(`).
- No documentation written into the repo (README, docs/, notes, ADRs, AGENTS.md, CHANGELOG, or other .md/.txt files).
- No TODO/FIXME/XXX/HACK or debug output leftovers.
- Delete dead code you touch.
- Leave one runnable check for non-trivial logic that fails when the behavior breaks.
- Run `python3 <skill-root>/scripts/gates.py check --brief <this-brief>` and `report --evidence <evidence.json>` before finishing.
- Stop (report BLOCKED) before any deploy, data deletion, third-party network call, or secret access.

Final message, exactly:
RESULT: PASS | ISSUES | BLOCKED
Branch / Worktree: <branch> (<worktree path>, base <ref>)
Files changed: <list>
Gates: <GREEN | RED + report.html and report.md paths>
Check: <command> -> exit <n>, tail: <last lines>
Verify: <command -> exit <n>, measured evidence | none>
Views: <view count and red-box counts | none>
Physical: <steps verified/total | none>
Ladder: <rung taken and existing code/stdlib reused>
Skipped: <what was skipped or not verified, plus each shortcut with its ceiling and upgrade path>
Doubts: <least certain points, one line each>
Encoded: <defect class -> level -> file, or none>
Changes: <each changed file and its one-line effect>
Ask: Are all of these changes right? Reply yes, or name what is wrong or missing.
User confirmation: pending
