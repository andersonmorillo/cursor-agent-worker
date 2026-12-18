Goal: <one sentence: what exists when this is done, and why the user wants it>
Owns: <space-separated paths, dirs or globs this worker may change; nothing else>
Check: <one shell command, run from the worktree root, whose exit 0 means this slice is done>
Deps: none   <or the exact new packages the lead allows; any other manifest change fails the gate>
Ladder: <the lead's answer to ponytail's ladder for this slice: what is skipped, what existing helper,
stdlib or platform feature to use. "new code" only when no rung above holds>

Data shape: <the types, schema or signatures this code must have, written out. The organizing structure
(state machine, table, typed model) is chosen here, not by you>
Imitate: <2-4 existing files that show the pattern to copy. Copy their shape, not their workarounds>
Understand the code by reading it: callers, types, tests. Do not write notes, summaries or docs anywhere
in the repo to help yourself or the next agent. For the principles named below, read
<pstack>/skills/principle-<name>/SKILL.md

Principles that apply: <pick 2-4 from poteto-mode's index, e.g. laziness-protocol, model-the-domain,
fix-root-causes, test-behavior-not-implementation, prove-it-works>

Standard (not optional; ponytail's AGENTS.md from your kickoff applies on top):
- Before writing, list every place the change must reach: callers, tests, fixtures, config, exports.
- Smallest complete change: take the first ladder rung that fully works (skip it, reuse the codebase,
  stdlib/platform, an installed dependency, one line, then minimum new code). No option, layer, wrapper or
  "for later" code nobody asked for. Lazy about the solution, never about callers and tests it breaks.
- Never cut validation at trust boundaries, error handling that prevents data loss, security, accessibility.
- Fix the cause. No guard, retry, timer or special case that hides a symptom. If the right fix is outside
  Owns, stop and report BLOCKED with what you would change.
- No comments of any kind: no line, trailing, block or doc comments, no docstrings, no lint-disable or
  type-ignore comments. If code needs a comment, rename or restructure it until it does not. Delete
  comments in lines you touch. No TODOs, no debug output.
- No documentation in the repo: no new or edited README, docs/, notes, ADRs, AGENTS.md, CHANGELOG or
  other .md/.txt files. The code and its tests are the documentation.
- Delete dead code you touch.
- Tests assert what a user can observe and fail when that behavior breaks.
- Run Check yourself and paste its real tail. "It compiles" is not proof.
- Commit on your branch in small commits, `git add` only files under Owns. Do not push and do not open a PR:
  the lead integrates. This overrides worker.md's PR rules.
- Stop (report BLOCKED) before any deploy, data deletion, network call to a third party, or secret access.

Last message, exactly:
RESULT: PASS | ISSUES | BLOCKED
Files changed: <list>
Check: <command> -> exit <n>, last lines: <tail>
Ladder: <the rung you took and the existing code or stdlib you reused>
Skipped: <what you skipped or did not check, and each shortcut with its limit and when to upgrade>
Doubts: <what you are least sure about, one line each>
