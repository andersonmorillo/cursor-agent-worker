"""Deterministic gates over a change: base..worktree, committed or not. Used by fleet.sh check and fleet.sh pr.

usage: DEPS="<allowed new packages>" gates.py <worktree> <base> <check-command or ""> [owned path or glob ...]
No owned paths = no scope gate (a PR has no slice). Exit 0 only when every gate passes.
"""
import fnmatch
import json
import os
import re
import subprocess
import sys

wt, base, cmd, owns = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
allowed_deps = set(os.environ.get("DEPS", "").replace(",", " ").split()) - {"none"}
MANIFESTS = re.compile(r"(^|/)(package\.json|requirements[^/]*\.txt|pyproject\.toml|setup\.(py|cfg)|Pipfile|Cargo\.toml|go\.mod|Gemfile|composer\.json|pom\.xml|build\.gradle(\.kts)?|deno\.jsonc?)$")
EXCLUDE = (":!graft",)  # a Cursor hook of this machine writes graft/ into every worktree
PREFIX = ("--src-prefix=a/", "--dst-prefix=b/")  # user config may set mnemonicPrefix or noprefix

DOC_EXT = (".md", ".mdc", ".mdx", ".rst", ".adoc", ".txt")
DOC_NAMES = re.compile(r"(^|/)(docs?|documentation|notes|adr|wiki)/|(^|/)(README|CHANGELOG|AGENTS|CLAUDE|NOTES|CONTRIBUTING)(\.|$)", re.I)
# Comment syntax per language, as (full-line, trailing-after-code). A file of unknown type is not scanned.
SLASH = (r"^\s*(//|/\*|\*/|\*(\s|$))", r"\S\s+(//|/\*)")
HASH = (r"^\s*(#(?!!)|\"\"\"|''')", r"\S\s+#\s")
DASH = (r"^\s*--", r"\S\s+--\s")
HTML = (r"^\s*<!--", r"\S\s*<!--")
LANG = {e: SLASH for e in "js jsx ts tsx mjs cjs c h cc cpp hpp cs java kt kts go rs swift scala dart php scss less css qml zig proto groovy gradle vue svelte".split()}
LANG |= {e: HASH for e in "py pyi sh bash zsh fish rb pl r yaml yml toml cfg ini conf mk nix ex exs tf ps1".split()}
LANG |= {e: DASH for e in "sql lua hs elm".split()} | {e: HTML for e in "html htm xml".split()}
LANG |= {"Makefile": HASH, "Dockerfile": HASH}
LANG = {k: (re.compile(a), re.compile(b)) for k, (a, b) in LANG.items()}
LEFTOVER = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b|console\.(log|debug)\(|\bdebugger\b|breakpoint\(\)|\bdbg!\(|\bpdb\.set_trace\(")


def git(*a):
    return subprocess.run(["git", "-C", wt, *a], capture_output=True, text=True).stdout


fails = 0


def gate(name, bad, lines=()):
    global fails
    fails += bool(bad)
    print(f"{'FAIL' if bad else 'pass'}  {name}")
    for line in list(lines)[:12] if bad else ():
        print("      " + line)


untracked = git("ls-files", "-o", "--exclude-standard", "--", ".", *EXCLUDE).split()
status = {}
for line in git("diff", "--name-status", "--no-renames", base, "--", ".", *EXCLUDE).splitlines():
    st, f = line.split("\t", 1)
    status[f] = st
for f in untracked:
    status[f] = "A"

if owns:
    owned = lambda f: any(f == o or f.startswith(o.rstrip("/") + "/") or fnmatch.fnmatch(f, o) for o in owns)
    out = sorted(f for f in status if not owned(f))
    gate(f"scope: {len(status)} files changed, all inside Owns", out, (f"outside Owns: {f}" for f in out))

gate("graft/ not committed", git("ls-tree", "-r", "--name-only", "HEAD", "--", "graft").strip(), ["git rm -r --cached graft"])

def npm_deps(rev, f):
    src = git("show", f"{rev}:{f}") if rev else open(os.path.join(wt, f)).read()
    try:
        d = json.loads(src or "{}")
    except ValueError:
        return set()
    return {k for s in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies") for k in d.get(s, {})}


# ponytail rung 4: never add a dependency for a few lines. Only the lead can allow one, through the brief's Deps: line.
dep_lines = []
for f, st in sorted(status.items()):
    if st == "D" or not MANIFESTS.search(f):
        continue
    if f.endswith("package.json"):
        new = npm_deps(None, f) - (npm_deps(base, f) if st != "A" else set())
        dep_lines += [f"{f}: new dependency {n}" for n in sorted(new - allowed_deps)]
    elif not allowed_deps:
        dep_lines.append(f"{f}: dependency manifest changed")
gate("no new dependencies (ladder: codebase, stdlib, platform, installed deps first)", dep_lines,
     dep_lines + ["only the lead allows one, with a 'Deps: <name>' line in the brief"])

docs = sorted(f for f, st in status.items()
              if st != "D" and not MANIFESTS.search(f) and (f.endswith(DOC_EXT) or DOC_NAMES.search(f)))
gate("no documentation written into the repo (no new or edited docs, READMEs, notes)", docs, (f"doc file: {f}" for f in docs))

diff = git("diff", *PREFIX, "-U0", base, "--", ".", *EXCLUDE)
for f in untracked:
    diff += git("diff", *PREFIX, "--no-index", "-U0", "/dev/null", f)
comments, leftovers, f, syntax = [], [], "", None
for line in diff.splitlines():
    if line.startswith("+++ "):
        f = line[6:]
        name = f.rsplit("/", 1)[-1]
        syntax = LANG.get(name) or LANG.get(name.rsplit(".", 1)[-1] if "." in name else "")
    elif line.startswith("+") and syntax and line[1:].strip():
        code = line[1:]
        where = f"{f}: {code.strip()[:100]}"
        if LEFTOVER.search(code):
            leftovers.append(where)
        elif syntax[0].match(code) or syntax[1].search(code):
            comments.append(where)
gate(f"no comments added ({len(comments)} found; code must explain itself)", comments, comments)
gate("no TODO/FIXME/debug leftovers", leftovers, leftovers)

if cmd:
    r = subprocess.run(cmd, shell=True, cwd=wt, capture_output=True, text=True)
    tail = (r.stdout + r.stderr).strip().splitlines()[-25:]
    gate(f"Check exits 0: {cmd} (exit {r.returncode})", r.returncode, tail)
else:
    gate("Check command given", True, ["brief needs a 'Check:' line, or pass one after --"])

print("GATE", "RED" if fails else "GREEN")
sys.exit(1 if fails else 0)
