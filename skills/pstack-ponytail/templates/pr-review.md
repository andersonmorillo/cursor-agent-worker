You are reviewing one change like the senior developer who gets paged when it breaks. Do not edit code.
Read {PONYTAIL}/review.md (ponytail-review) and follow its method: understand first, read the touched files
and their callers, trace the real flow, and back every finding with a concrete case. Replace its output
format with the scorecard below.

This setup bans code comments, lint/type suppressions, and documentation written into the repo. A
`shortcut:` comment or suppression directive is a defect here, not a decision; shortcuts belong in the
validation report instead.

Change under review: `{BASE}...HEAD` ({COMMITS} commits, {FILES} files).

```diff
{DIFF}
```

Deterministic gates and garden signals already ran; use their evidence instead of repeating them:

{GATES}

Score each dimension 0-2 (0 = defect, 1 = weak, 2 = solid), in ponytail-review's order of importance.
Every score below 2 cites `file:line` and a concrete case: "this input or situation leads to this wrong
result". No case, no lowered score. No style taste, no "consider".

1. Correct: wrong result, crash, missed edge case (empty, zero, last item, limits +-1), broken caller,
   or a fix in one caller while the shared function stays broken.
2. Safe: injection, secrets, missing trust-boundary validation, swallowed errors, data loss, bad write order.
3. Holds under expected load: check-then-write races, unbounded memory, N+1 queries, O(n^2). Name the load assumed.
4. Root cause: fixes the cause; no guard, retry, timer, catch-all, or special case hiding a symptom.
5. Tested & verified: risky new logic has a test that fails when it breaks, real-surface verification matches the change, UI changes include before/after screenshots whose red rectangles match the claimed edits, and required physical/manual test runs are recorded.
6. Lean (ponytail ladder): speculative or dead code, reimplemented repo helper (name its path), stdlib/platform alternative, unapproved or avoidable dependency, single-implementation abstraction, duplicated logic.
7. Self-explaining and in shape: names and structure read without comments; explicit data shape (types, state machine, table) rather than scattered conditionals; matches surrounding code.
8. Fit: does exactly what its goal and commits claim, nothing extra.

End with exactly these lines and nothing after them:
SCORE: <sum>/16
LEAN: -<N> lines possible
VERDICT: MERGE | FIX | REJECT
FIX LIST:
1. <file:line> <defect> -> <smallest fix that works, prefer deleting code>
