#!/usr/bin/env python3
import argparse
from contextlib import contextmanager
import fnmatch
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

MANIFESTS = re.compile(
    r"(^|/)(package\.json|requirements[^/]*\.txt|pyproject\.toml|setup\.(py|cfg)|Pipfile|Cargo\.toml|go\.mod|Gemfile|composer\.json|pom\.xml|build\.gradle(\.kts)?|deno\.jsonc?)$"
)
DOC_EXT = (".md", ".mdc", ".mdx", ".rst", ".adoc", ".txt")
DOC_NAMES = re.compile(
    r"(^|/)(docs?|documentation|notes|adr|wiki)/|(^|/)(README|CHANGELOG|AGENTS|CLAUDE|NOTES|CONTRIBUTING)(\.|$)",
    re.I,
)
TEST_FILE = re.compile(
    r"(^|/)(tests?|__tests__|spec)/|(_test|\.test|\.spec)\.[^.]+$|(^|/)test_[^/]+\.[^.]+$",
    re.I,
)
SLASH = (r"^\s*(//|/\*|\*/|\*(\s|$))", r"\S\s+(//|/\*)")
HASH = (r"^\s*(#(?!!)|\"\"\"|''')", r"\S\s+#\s")
DASH = (r"^\s*--", r"\S\s+--\s")
HTML = (r"^\s*<!--", r"\S\s*<!--")
LANG = {
    e: SLASH
    for e in "js jsx ts tsx mjs cjs c h cc cpp hpp cs java kt kts go rs swift scala dart php scss less css qml zig proto groovy gradle vue svelte".split()
}
LANG |= {
    e: HASH
    for e in "py pyi sh bash zsh fish rb pl r yaml yml toml cfg ini conf mk nix ex exs tf ps1".split()
}
LANG |= {e: DASH for e in "sql lua hs elm".split()}
LANG |= {e: HTML for e in "html htm xml".split()}
LANG |= {"Makefile": HASH, "Dockerfile": HASH}
LANG = {k: (re.compile(a), re.compile(b)) for k, (a, b) in LANG.items()}
LEFTOVER = re.compile(
    r"\b(TODO|FIXME|XXX|HACK)\b|console\.(log|debug)\(|\bdebugger\b|breakpoint\(\)|\bdbg!\(|\bpdb\.set_trace\("
)
SUPPRESSION = re.compile(
    r"(eslint-disable|@ts-ignore|@ts-expect-error|@ts-nocheck|\bnoqa\b|type:\s*ignore|pylint:\s*disable|\bnolint\b|#\[allow\(|rubocop:disable|biome-ignore|stylelint-disable|prettier-ignore)"
)
PREFIX = ("--src-prefix=a/", "--dst-prefix=b/")
PSTACK_CACHES = (
    ".claude/plugins/cache",
    ".cursor/plugins/cache",
    ".agents/plugins/cache",
)
TEMPLATE_REVIEW = Path(__file__).resolve().parent.parent / "templates" / "pr-review.md"
RUBRIC_MARKER = "Score each dimension 0-2"
LARGE_NET_THRESHOLD = 300
MAX_GATE_LINES = 12
MAX_CMD_TAIL = 25


def run_git(repo, *args):
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        errors="replace",
    )


def git_out(repo, *args):
    return run_git(repo, *args).stdout


def git_ok(repo, *args):
    res = run_git(repo, *args)
    return res.stdout.strip() if res.returncode == 0 else ""


def version_key(path):
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part)
        for part in re.split(r"(\d+)", path.name)
        if part
    )


def find_pstack():
    home = Path.home()
    candidates = []
    for rel in PSTACK_CACHES:
        cache = home / rel
        if not cache.is_dir():
            continue
        for marker in (
            "*/pstack/*/skills/poteto-mode/worker.md",
            "*/pstack/*/skills/poteto-mode/SKILL.md",
        ):
            for hit in cache.glob(marker):
                candidates.append(hit.parents[2])
    if not candidates:
        return None
    unique = sorted(set(candidates), key=version_key)
    return str(unique[-1])


def split_items(values):
    items = []
    for value in values or ():
        items.extend(part for part in value.replace(",", " ").split() if part)
    return items


def parse_brief(path):
    fields = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        for key in ("Owns", "Check", "Verify", "Deps"):
            prefix = f"{key}:"
            if line.startswith(prefix) and key not in fields:
                fields[key] = line[len(prefix) :].strip()
    return fields


def syntax_for(path):
    name = path.rsplit("/", 1)[-1]
    return LANG.get(name) or LANG.get(name.rsplit(".", 1)[-1] if "." in name else "")


def file_role(path):
    if MANIFESTS.search(path):
        return "manifest"
    if path.endswith(DOC_EXT) or DOC_NAMES.search(path):
        return "doc"
    if TEST_FILE.search(path):
        return "test"
    if syntax_for(path):
        return "source"
    return "other"


def resolve_default_base(repo):
    sym = git_ok(repo, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD")
    if sym:
        return sym
    for candidate in ("main", "master"):
        if git_ok(repo, "rev-parse", "-q", "--verify", candidate):
            return candidate
    return "HEAD"


def resolve_refs(repo, base_arg, head_arg):
    if not head_arg:
        base_ref = base_arg or "HEAD"
        base_sha = git_ok(repo, "rev-parse", "--verify", f"{base_ref}^{{commit}}")
        if not base_sha:
            raise SystemExit(f"cannot resolve base ref: {base_ref}")
        return {
            "base_ref": base_ref,
            "head_ref": "worktree",
            "base_sha": base_sha,
            "head_sha": None,
            "merge_base": base_sha,
        }

    head_ref = head_arg
    base_ref = base_arg
    if head_arg.startswith("#") and head_arg[1:].isdigit():
        pr_num = head_arg[1:]
        fetch_ref = f"refs/pstack-ponytail/pr-{pr_num}"
        fetched = run_git(repo, "fetch", "-q", "origin", f"+pull/{pr_num}/head:{fetch_ref}")
        if fetched.returncode != 0:
            raise SystemExit(f"failed to fetch PR {head_arg}: {fetched.stderr.strip()}")
        head_ref = fetch_ref
        if not base_ref and shutil.which("gh"):
            res = subprocess.run(
                ["gh", "pr", "view", pr_num, "--json", "baseRefName", "-q", ".baseRefName"],
                cwd=repo,
                capture_output=True,
                text=True,
            )
            detected = res.stdout.strip() if res.returncode == 0 else ""
            if detected:
                base_ref = f"origin/{detected}"

    base_ref = base_ref or resolve_default_base(repo)
    base_sha = git_ok(repo, "rev-parse", "--verify", f"{base_ref}^{{commit}}")
    if not base_sha:
        raise SystemExit(f"cannot resolve base ref: {base_ref}")
    head_sha = git_ok(repo, "rev-parse", "--verify", f"{head_ref}^{{commit}}")
    if not head_sha:
        raise SystemExit(f"cannot resolve head ref: {head_ref}")
    merge_base = git_ok(repo, "merge-base", base_sha, head_sha) or base_sha
    return {
        "base_ref": base_ref,
        "head_ref": head_ref,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "merge_base": merge_base,
    }


def parse_name_status_z(raw):
    parts = raw.split("\0")
    status = {}
    i = 0
    while i + 1 < len(parts):
        st, path = parts[i], parts[i + 1]
        i += 2
        if path:
            status[path] = st
    return status


def parse_numstat_z(raw):
    stats = {}
    for entry in raw.split("\0"):
        if not entry:
            continue
        fields = entry.split("\t", 2)
        if len(fields) != 3:
            continue
        ins, dels, path = fields
        binary = ins == "-" or dels == "-"
        stats[path] = {
            "ins": 0 if binary else int(ins),
            "del": 0 if binary else int(dels),
            "binary": binary,
        }
    return stats


def count_file_stats(path):
    try:
        data = Path(path).read_bytes()
    except OSError:
        return {"ins": 0, "del": 0, "binary": False}
    if b"\x00" in data[:8192]:
        return {"ins": 0, "del": 0, "binary": True}
    return {"ins": len(data.splitlines()), "del": 0, "binary": False}


def collect_changes(repo, merge_base, head_sha):
    if head_sha is None:
        untracked = [
            p
            for p in git_out(repo, "ls-files", "-z", "-o", "--exclude-standard").split("\0")
            if p
        ]
        status = parse_name_status_z(
            git_out(repo, "diff", "-z", "--name-status", "--no-renames", merge_base)
        )
        stats = parse_numstat_z(
            git_out(repo, "diff", "-z", "--numstat", "--no-renames", merge_base)
        )
        diff_parts = [git_out(repo, "diff", *PREFIX, "-U0", merge_base)]
        for rel in untracked:
            status[rel] = "A"
            stats[rel] = count_file_stats(Path(repo) / rel)
            diff_parts.append(
                git_out(repo, "diff", *PREFIX, "--no-index", "-U0", "/dev/null", rel)
            )
        diff_text = "\n".join(part for part in diff_parts if part)
        commits = 0
    else:
        untracked = []
        status = parse_name_status_z(
            git_out(repo, "diff", "-z", "--name-status", "--no-renames", merge_base, head_sha)
        )
        stats = parse_numstat_z(
            git_out(repo, "diff", "-z", "--numstat", "--no-renames", merge_base, head_sha)
        )
        diff_text = git_out(repo, "diff", *PREFIX, "-U0", merge_base, head_sha)
        raw_count = git_ok(repo, "rev-list", "--count", f"{merge_base}..{head_sha}")
        commits = int(raw_count) if raw_count.isdigit() else 0
    return {
        "status": status,
        "untracked": untracked,
        "stats": stats,
        "diff_text": diff_text,
        "commits": commits,
    }


def npm_deps(repo, rev, rel_path):
    if rev is None:
        try:
            src = (Path(repo) / rel_path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return set()
    else:
        src = git_out(repo, "show", f"{rev}:{rel_path}")
    try:
        data = json.loads(src or "{}")
    except ValueError:
        return set()
    if not isinstance(data, dict):
        return set()
    deps = set()
    for section in (
        "dependencies",
        "devDependencies",
        "peerDependencies",
        "optionalDependencies",
    ):
        block = data.get(section)
        if isinstance(block, dict):
            deps.update(block.keys())
    return deps


def scan_added_lines(diff_text):
    comments = []
    suppressions = []
    leftovers = []
    current_file = ""
    syntax = None
    in_hunk = False
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            in_hunk = False
            current_file = ""
            syntax = None
        elif not in_hunk and line.startswith("+++ "):
            target = line[4:]
            if target == "/dev/null":
                current_file = ""
                syntax = None
            else:
                current_file = target[2:] if target.startswith("b/") else target
                syntax = syntax_for(current_file)
        elif line.startswith("@@ "):
            in_hunk = True
        elif in_hunk and line.startswith("+") and syntax and line[1:].strip():
            code = line[1:]
            where = f"{current_file}: {code.strip()[:100]}"
            if LEFTOVER.search(code):
                leftovers.append(where)
            elif SUPPRESSION.search(code):
                suppressions.append(where)
            elif syntax[0].match(code) or syntax[1].search(code):
                comments.append(where)
    return comments, suppressions, leftovers


def make_gate(name, bad, lines=(), exit_code=None, tail=()):
    return {
        "name": name,
        "passed": not bad,
        "lines": list(lines)[:MAX_GATE_LINES] if bad else [],
        "exit_code": exit_code,
        "tail": list(tail),
    }


def run_command_gate(label, cmd, cwd):
    res = subprocess.run(
        cmd,
        shell=True,
        cwd=cwd,
        capture_output=True,
        text=True,
        errors="replace",
    )
    tail = (res.stdout + res.stderr).strip().splitlines()[-MAX_CMD_TAIL:]
    return make_gate(f"{label} exits 0: {cmd} (exit {res.returncode})", res.returncode != 0, tail, res.returncode, tail)


@contextmanager
def checkout_if_needed(repo, head_sha, needs_exec):
    if head_sha is None or not needs_exec:
        yield repo
        return
    with tempfile.TemporaryDirectory(prefix="pstack-ponytail-wt-") as tmp:
        wt_path = Path(tmp) / "wt"
        added = run_git(repo, "worktree", "add", "-q", "--detach", str(wt_path), head_sha)
        if added.returncode != 0:
            raise SystemExit(f"failed to create detached worktree: {added.stderr.strip()}")
        try:
            yield wt_path
        finally:
            run_git(repo, "worktree", "remove", "--force", str(wt_path))


def matches_any(path, owns):
    return any(
        path == item
        or path.startswith(item.rstrip("/") + "/")
        or fnmatch.fnmatch(path, item)
        for item in owns
    )


def evaluate(repo, refs, owns, allowed_deps, check_cmd, verify_cmd):
    changes = collect_changes(repo, refs["merge_base"], refs["head_sha"])
    status = changes["status"]
    gates = []

    if owns:
        out_of_scope = sorted(f for f in status if not matches_any(f, owns))
        gates.append(
            make_gate(
                f"scope: {len(status)} files changed, all inside Owns",
                bool(out_of_scope),
                [f"outside Owns: {f}" for f in out_of_scope],
            )
        )

    dep_lines = []
    manifest_notes = []
    for f, st in sorted(status.items()):
        if st == "D" or not MANIFESTS.search(f):
            continue
        if f.endswith("package.json"):
            base_deps = npm_deps(repo, refs["merge_base"], f) if st != "A" else set()
            head_deps = npm_deps(repo, refs["head_sha"], f)
            added = sorted(head_deps - base_deps - allowed_deps)
            dep_lines.extend(f"{f}: new dependency {dep}" for dep in added)
        elif not allowed_deps:
            dep_lines.append(f"{f}: dependency manifest changed")
        else:
            manifest_notes.append(f"{f}: allowed via --deps (not package-diffed)")
    gates.append(
        make_gate(
            "no new dependencies (ladder: codebase, stdlib, platform, installed deps first)",
            bool(dep_lines),
            dep_lines + ["allow explicitly via --deps <name> or brief 'Deps: <name>'"],
        )
    )

    docs = sorted(
        f
        for f, st in status.items()
        if st != "D" and not MANIFESTS.search(f) and (f.endswith(DOC_EXT) or DOC_NAMES.search(f))
    )
    gates.append(
        make_gate(
            "no documentation written into the repo",
            bool(docs),
            [f"doc file: {f}" for f in docs],
        )
    )

    comments, suppressions, leftovers = scan_added_lines(changes["diff_text"])
    gates.append(
        make_gate(
            f"no comments added ({len(comments)} found)",
            bool(comments),
            comments,
        )
    )
    gates.append(
        make_gate(
            f"no lint/type suppressions added ({len(suppressions)} found)",
            bool(suppressions),
            suppressions,
        )
    )
    gates.append(
        make_gate(
            f"no TODO/FIXME/debug leftovers ({len(leftovers)} found)",
            bool(leftovers),
            leftovers,
        )
    )

    needs_exec = bool(check_cmd or verify_cmd)
    with checkout_if_needed(repo, refs["head_sha"], needs_exec) as run_cwd:
        if check_cmd:
            gates.append(run_command_gate("Check", check_cmd, run_cwd))
        else:
            gates.append(
                make_gate(
                    "Check command given",
                    True,
                    ["pass --check '<cmd>' or set 'Check:' in brief"],
                )
            )
        if verify_cmd:
            gates.append(run_command_gate("Verify", verify_cmd, run_cwd))

    roles = {"source": [], "test": [], "manifest": [], "doc": [], "other": []}
    binary_files = []
    unscanned_files = []
    insertions = 0
    deletions = 0
    for f, st in sorted(status.items()):
        role = file_role(f)
        roles[role].append(f)
        stat = changes["stats"].get(f, {"ins": 0, "del": 0, "binary": False})
        insertions += stat["ins"]
        deletions += stat["del"]
        if stat["binary"]:
            binary_files.append(f)
        elif st != "D" and role == "other":
            unscanned_files.append(f)

    net_lines = insertions - deletions
    signals = []
    if roles["source"] and not roles["test"]:
        signals.append(
            {
                "code": "source-without-test",
                "message": f"{len(roles['source'])} source file(s) changed with 0 test files changed",
            }
        )
    if net_lines > LARGE_NET_THRESHOLD:
        signals.append(
            {
                "code": "large-net-addition",
                "message": f"+{insertions}/-{deletions} (net +{net_lines}) exceeds {LARGE_NET_THRESHOLD} lines; verify it cannot be shrunk or split",
            }
        )
    if roles["manifest"]:
        detail = ", ".join(roles["manifest"])
        if manifest_notes:
            detail += " (" + "; ".join(manifest_notes) + ")"
        signals.append({"code": "manifest-changed", "message": detail})
    if unscanned_files:
        signals.append(
            {
                "code": "unscanned-files",
                "message": "comment/suppression gates skipped unknown extension(s): "
                + ", ".join(unscanned_files[:12]),
            }
        )
    if binary_files:
        signals.append(
            {
                "code": "binary-files",
                "message": "binary file(s) changed: " + ", ".join(binary_files[:12]),
            }
        )
    if not verify_cmd:
        signals.append(
            {
                "code": "no-verify-run",
                "message": "no --verify command ran; runtime/surface/formal verification is still unmeasured",
            }
        )

    passed = all(g["passed"] for g in gates)
    return {
        "gate": "GREEN" if passed else "RED",
        "base_ref": refs["base_ref"],
        "head_ref": refs["head_ref"],
        "base_sha": refs["base_sha"],
        "head_sha": refs["head_sha"],
        "merge_base": refs["merge_base"],
        "commits": changes["commits"],
        "files_changed": len(status),
        "insertions": insertions,
        "deletions": deletions,
        "net_lines": net_lines,
        "roles": {k: len(v) for k, v in roles.items()},
        "pstack_root": find_pstack(),
        "signals": signals,
        "gates": gates,
    }


def print_gates_text(result):
    for g in result["gates"]:
        status = "pass" if g["passed"] else "FAIL"
        print(f"{status}  {g['name']}")
        for line in g["lines"]:
            print("      " + line)
    print(f"GATE {result['gate']}")


def rubric_text():
    if not TEMPLATE_REVIEW.is_file():
        return ""
    text = TEMPLATE_REVIEW.read_text(encoding="utf-8")
    idx = text.find(RUBRIC_MARKER)
    return text[idx:].strip() if idx != -1 else text.strip()


def render_markdown(result, title, ponytail_level):
    heading = title or f"{result['head_ref']} vs {result['base_ref']}"
    net = f"+{result['net_lines']}" if result["net_lines"] >= 0 else str(result["net_lines"])
    pstack = result["pstack_root"] or "not installed"
    lines = [
        f"# Validation report: {heading}",
        "",
        f"GATE: **{result['gate']}**",
        "",
        "| Field | Value |",
        "| --- | --- |",
        f"| Base | `{result['base_ref']}` (`{result['base_sha'][:8]}`) |",
        f"| Head | `{result['head_ref']}` (`{result['head_sha'][:8] if result['head_sha'] else 'worktree'}`) |",
        f"| Merge-base | `{result['merge_base'][:8]}` |",
        f"| Commits | {result['commits']} |",
        f"| Files changed | {result['files_changed']} |",
        f"| Diffstat | +{result['insertions']} / -{result['deletions']} (net {net}) |",
        f"| pstack | `{pstack}` |",
        f"| Ponytail level | `{ponytail_level}` |",
        "",
        "## 1. Garden and shape signals",
        "",
        "| Role | Count |",
        "| --- | --- |",
    ]
    for role, count in result["roles"].items():
        lines.append(f"| {role} | {count} |")
    lines.append("")
    if result["signals"]:
        for sig in result["signals"]:
            lines.append(f"- `{sig['code']}`: {sig['message']}")
    else:
        lines.append("- none")
    lines.extend(
        [
            "",
            "## 2. Deterministic validation gates",
            "",
            "| Status | Gate |",
            "| --- | --- |",
        ]
    )
    for g in result["gates"]:
        status = "pass" if g["passed"] else "FAIL"
        name = g["name"].replace("|", "\\|")
        lines.append(f"| {status} | {name} |")
    for g in result["gates"]:
        if not g["passed"] and g["lines"]:
            lines.extend(["", f"### Failed: {g['name']}", "", "```"])
            lines.extend(g["lines"])
            lines.append("```")
        elif g["passed"] and g["tail"]:
            lines.extend(["", f"### Output tail: {g['name']}", "", "```"])
            lines.extend(g["tail"])
            lines.append("```")
    lines.extend(
        [
            "",
            "## 3. Verification evidence",
            "",
            "- Surface tested: <fill: unit / CLI / UI / runtime / property / formal>",
            "- Measured: <command output, screenshot, trace, or proof>",
            "- Inferred: <claims derived from code reading, not executed>",
            "- Not verified: <gaps remaining>",
            "- Shortcuts and limits: <each deliberate simplification and when to upgrade>",
            "",
            "## 4. Review scorecard",
            "",
        ]
    )
    rubric = rubric_text()
    if rubric:
        lines.append(rubric)
    else:
        lines.append("VERDICT: <MERGE | FIX | REJECT>")
    lines.extend(
        [
            "",
            "## 5. Defect-to-check encoding",
            "",
            "| Defect class | Highest level (architecture / type-lint-dep / test-gate / rubric) | Enforcing file or rule | Status |",
            "| --- | --- | --- | --- |",
            "| <none or class> | <level> | <path> | <encoded or open> |",
            "",
        ]
    )
    return "\n".join(lines)


def default_report_path(repo, head_ref):
    common = git_ok(repo, "rev-parse", "--git-common-dir")
    base_dir = Path(common) if common else Path(repo) / ".git"
    if not base_dir.is_absolute():
        base_dir = Path(repo) / base_dir
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", head_ref).strip("-") or "worktree"
    return base_dir / "pstack-ponytail" / "reports" / slug / "report.md"


def add_common_flags(parser):
    parser.add_argument("--repo", default=".")
    parser.add_argument("--base", default=None)
    parser.add_argument("--head", default=None)
    parser.add_argument("--brief", default=None)
    parser.add_argument("--owns", nargs="*", default=None)
    parser.add_argument("--deps", nargs="*", default=None)
    parser.add_argument("--check", default=None)
    parser.add_argument("--verify", default=None)
    parser.add_argument("--json", action="store_true")


def resolve_inputs(args):
    brief = parse_brief(args.brief) if args.brief else {}
    owns = split_items(args.owns if args.owns is not None else [brief.get("Owns", "")])
    deps_raw = split_items(args.deps if args.deps is not None else [brief.get("Deps", "")])
    allowed_deps = {d for d in deps_raw if d.lower() != "none"}
    check_cmd = args.check if args.check is not None else brief.get("Check", "")
    verify_cmd = args.verify if args.verify is not None else brief.get("Verify", "")
    return owns, allowed_deps, check_cmd, verify_cmd


def main(argv=None):
    parser = argparse.ArgumentParser(prog="gates.py")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("pstack")
    check_p = sub.add_parser("check")
    add_common_flags(check_p)
    report_p = sub.add_parser("report")
    add_common_flags(report_p)
    report_p.add_argument("--ponytail", choices=("lite", "full", "ultra"), default="full")
    report_p.add_argument("--out", default=None)
    report_p.add_argument("--title", default=None)
    args = parser.parse_args(argv)

    if args.command == "pstack":
        found = find_pstack()
        if not found:
            print("pstack not installed", file=sys.stderr)
            return 1
        print(found)
        return 0

    repo_root = git_ok(Path(args.repo).resolve(), "rev-parse", "--show-toplevel")
    if not repo_root:
        raise SystemExit(f"not a git repository: {args.repo}")
    repo = Path(repo_root)
    owns, allowed_deps, check_cmd, verify_cmd = resolve_inputs(args)
    refs = resolve_refs(repo, args.base, args.head)
    result = evaluate(repo, refs, owns, allowed_deps, check_cmd, verify_cmd)

    if args.command == "report":
        report_path = Path(args.out) if args.out else default_report_path(repo, refs["head_ref"])
        report_path.parent.mkdir(parents=True, exist_ok=True)
        markdown = render_markdown(result, args.title, args.ponytail)
        report_path.write_text(markdown, encoding="utf-8")
        result["report_path"] = str(report_path)
        result["ponytail"] = args.ponytail
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print_gates_text(result)
            print(f"report: {report_path}")
    elif args.json:
        print(json.dumps(result, indent=2))
    else:
        print_gates_text(result)

    return 0 if result["gate"] == "GREEN" else 1


if __name__ == "__main__":
    sys.exit(main())
