#!/usr/bin/env python3
import argparse
import base64
from contextlib import contextmanager
import fnmatch
import html
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib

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
PNG_SIG = b"\x89PNG\r\n\x1a\n"
PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
MAX_PNG_PIXELS = 25_000_000
DIFF_THRESHOLD = 12
DIFF_CELL = 8
DIFF_PAD = 4
DIFF_MAX_BOXES = 20
IMAGE_MIMES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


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


def make_gate(name, bad, lines=(), exit_code=None, tail=(), cmd=None, duration_ms=None):
    return {
        "name": name,
        "passed": not bad,
        "lines": list(lines)[:MAX_GATE_LINES] if bad else [],
        "exit_code": exit_code,
        "tail": list(tail),
        "cmd": cmd,
        "duration_ms": duration_ms,
    }


def run_command_gate(label, cmd, cwd):
    start = time.monotonic()
    res = subprocess.run(
        cmd,
        shell=True,
        cwd=cwd,
        capture_output=True,
        text=True,
        errors="replace",
    )
    duration_ms = round((time.monotonic() - start) * 1000)
    tail = (res.stdout + res.stderr).strip().splitlines()[-MAX_CMD_TAIL:]
    return make_gate(
        f"{label} exits 0: {cmd} (exit {res.returncode})",
        res.returncode != 0,
        tail,
        res.returncode,
        tail,
        cmd=cmd,
        duration_ms=duration_ms,
    )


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
    files = []
    binary_files = []
    unscanned_files = []
    insertions = 0
    deletions = 0
    for f, st in sorted(status.items()):
        role = file_role(f)
        roles[role].append(f)
        stat = changes["stats"].get(f, {"ins": 0, "del": 0, "binary": False})
        files.append({"path": f, "status": st, "ins": stat["ins"], "del": stat["del"], "role": role})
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
        "files": files,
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


def esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def image_mime(path, data):
    if data.startswith(PNG_SIG):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return IMAGE_MIMES.get(path.suffix.lower())


def image_size(data, mime):
    if mime == "image/png" and len(data) >= 24 and data[12:16] == b"IHDR":
        return struct.unpack(">II", data[16:24])
    if mime == "image/gif" and len(data) >= 10:
        return struct.unpack("<HH", data[6:10])
    return None


def _paeth(a, b, c):
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png(data):
    if not data.startswith(PNG_SIG):
        raise ValueError("not a PNG image")
    pos = 8
    ihdr = None
    plte = b""
    trns = b""
    idat = []
    while pos + 8 <= len(data):
        length, ctype = struct.unpack(">I4s", data[pos : pos + 8])
        pos += 8
        if pos + length + 4 > len(data):
            raise ValueError("truncated PNG chunk")
        chunk = data[pos : pos + length]
        pos += length + 4
        if ctype == b"IHDR":
            if length != 13:
                raise ValueError("invalid IHDR chunk")
            ihdr = struct.unpack(">IIBBBBB", chunk)
        elif ctype == b"PLTE":
            plte = chunk
        elif ctype == b"tRNS":
            trns = chunk
        elif ctype == b"IDAT":
            idat.append(chunk)
        elif ctype == b"IEND":
            break
    if ihdr is None:
        raise ValueError("missing IHDR chunk")
    width, height, bit_depth, color_type, compression, filter_method, interlace = ihdr
    if width == 0 or height == 0 or width * height > MAX_PNG_PIXELS:
        raise ValueError("PNG dimensions out of supported range")
    if bit_depth != 8 or compression != 0 or filter_method != 0 or interlace != 0:
        raise ValueError("only 8-bit non-interlaced PNGs are supported")
    bpp = PNG_CHANNELS.get(color_type)
    if bpp is None:
        raise ValueError(f"unsupported PNG color type {color_type}")
    stride = width * bpp
    expected = height * (1 + stride)
    decomp = zlib.decompressobj()
    raw = decomp.decompress(b"".join(idat), expected + 1)
    if len(raw) != expected or decomp.unconsumed_tail:
        raise ValueError("unexpected PNG pixel stream length")

    palette = None
    if color_type == 3:
        if not plte or len(plte) % 3 != 0:
            raise ValueError("missing or invalid PNG palette")
        count = len(plte) // 3
        palette = [
            bytes((plte[i * 3], plte[i * 3 + 1], plte[i * 3 + 2], trns[i] if i < len(trns) else 255))
            for i in range(count)
        ]

    rows = []
    prev = bytearray(stride)
    offset = 0
    for _ in range(height):
        ftype = raw[offset]
        offset += 1
        line = raw[offset : offset + stride]
        offset += stride
        if ftype == 0:
            cur = bytearray(line)
        elif ftype == 1:
            cur = bytearray(stride)
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (line[i] + left) & 255
        elif ftype == 2:
            cur = bytearray((line[i] + prev[i]) & 255 for i in range(stride))
        elif ftype == 3:
            cur = bytearray(stride)
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
        elif ftype == 4:
            cur = bytearray(stride)
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                up = prev[i]
                up_left = prev[i - bpp] if i >= bpp else 0
                cur[i] = (line[i] + _paeth(left, up, up_left)) & 255
        else:
            raise ValueError(f"unsupported PNG filter type {ftype}")
        prev = cur
        if color_type == 6:
            rows.append(bytes(cur))
        elif color_type == 2:
            rgba = bytearray(width * 4)
            rgba[0::4] = cur[0::3]
            rgba[1::4] = cur[1::3]
            rgba[2::4] = cur[2::3]
            rgba[3::4] = b"\xff" * width
            rows.append(bytes(rgba))
        elif color_type == 0:
            rgba = bytearray(width * 4)
            rgba[0::4] = cur
            rgba[1::4] = cur
            rgba[2::4] = cur
            rgba[3::4] = b"\xff" * width
            rows.append(bytes(rgba))
        elif color_type == 4:
            rgba = bytearray(width * 4)
            gray = cur[0::2]
            rgba[0::4] = gray
            rgba[1::4] = gray
            rgba[2::4] = gray
            rgba[3::4] = cur[1::2]
            rows.append(bytes(rgba))
        else:
            try:
                rows.append(b"".join(palette[idx] for idx in cur))
            except IndexError as exc:
                raise ValueError("corrupt PNG palette index") from exc
    return width, height, rows


def _mark_cell(active, gx, gy, x0, y0, x1, y1):
    box = active.get((gx, gy))
    if box is None:
        active[(gx, gy)] = [x0, y0, x1, y1]
    else:
        if x0 < box[0]:
            box[0] = x0
        if y0 < box[1]:
            box[1] = y0
        if x1 > box[2]:
            box[2] = x1
        if y1 > box[3]:
            box[3] = y1


def diff_png_boxes(before_bytes, after_bytes, threshold=DIFF_THRESHOLD, cell=DIFF_CELL, pad=DIFF_PAD, max_boxes=DIFF_MAX_BOXES):
    w1, h1, rows1 = decode_png(before_bytes)
    w2, h2, rows2 = decode_png(after_bytes)
    w = max(w1, w2)
    h = max(h1, h2)
    min_w = min(w1, w2)
    min_h = min(h1, h2)
    active = {}
    changed_px = 0
    for y in range(h):
        gy = y // cell
        if y >= min_h:
            changed_px += w
            for gx in range((w + cell - 1) // cell):
                x0 = gx * cell
                x1 = min(w, x0 + cell) - 1
                _mark_cell(active, gx, gy, x0, y, x1, y)
            continue
        r1 = rows1[y]
        r2 = rows2[y]
        if w1 == w2 and r1 == r2:
            continue
        for gx in range((min_w + cell - 1) // cell):
            x0 = gx * cell
            x1 = min(min_w, x0 + cell)
            s1 = r1[x0 * 4 : x1 * 4]
            s2 = r2[x0 * 4 : x1 * 4]
            if s1 == s2:
                continue
            cmin = None
            cmax = 0
            for x in range(x0, x1):
                off = (x - x0) * 4
                if (
                    abs(s1[off] - s2[off]) > threshold
                    or abs(s1[off + 1] - s2[off + 1]) > threshold
                    or abs(s1[off + 2] - s2[off + 2]) > threshold
                    or abs(s1[off + 3] - s2[off + 3]) > threshold
                ):
                    changed_px += 1
                    if cmin is None:
                        cmin = x
                    cmax = x
            if cmin is not None:
                _mark_cell(active, gx, gy, cmin, y, cmax, y)
        if w > min_w:
            changed_px += w - min_w
            for gx in range(min_w // cell, (w + cell - 1) // cell):
                x0 = max(min_w, gx * cell)
                x1 = min(w, (gx + 1) * cell) - 1
                _mark_cell(active, gx, gy, x0, y, x1, y)

    visited = set()
    raw_boxes = []
    for start in active:
        if start in visited:
            continue
        stack = [start]
        visited.add(start)
        bx0, by0, bx1, by1 = active[start]
        while stack:
            cx, cy = stack.pop()
            cb = active[(cx, cy)]
            bx0 = min(bx0, cb[0])
            by0 = min(by0, cb[1])
            bx1 = max(bx1, cb[2])
            by1 = max(by1, cb[3])
            for dx in range(-2, 3):
                for dy in range(-2, 3):
                    nb = (cx + dx, cy + dy)
                    if nb in active and nb not in visited:
                        visited.add(nb)
                        stack.append(nb)
        px0 = max(0, bx0 - pad)
        py0 = max(0, by0 - pad)
        px1 = min(w - 1, bx1 + pad)
        py1 = min(h - 1, by1 + pad)
        raw_boxes.append((px0, py0, px1 - px0 + 1, py1 - py0 + 1))

    raw_boxes.sort(key=lambda b: b[2] * b[3], reverse=True)
    selected = sorted(raw_boxes[:max_boxes], key=lambda b: (b[1], b[0]))
    boxes = [
        {"x": x, "y": y, "w": bw, "h": bh, "type": "Changed", "label": f"Region {idx}", "note": "Pixel delta above threshold"}
        for idx, (x, y, bw, bh) in enumerate(selected, 1)
    ]
    return {
        "before_size": [w1, h1],
        "after_size": [w2, h2],
        "canvas_size": [w, h],
        "resized": (w1, h1) != (w2, h2),
        "changed_px": changed_px,
        "changed_pct": round(changed_px * 100.0 / (w * h), 2),
        "boxes": boxes,
        "truncated_boxes": max(0, len(raw_boxes) - max_boxes),
    }


def load_evidence(path):
    if not path:
        return {}
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise SystemExit(f"evidence file must be a JSON object: {path}")
    return raw


def _read_image_entry(raw_path, base_dir):
    if not raw_path:
        return None
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    if not candidate.is_file():
        return {"path": str(raw_path), "error": f"file not found: {raw_path}"}
    data = candidate.read_bytes()
    mime = image_mime(candidate, data)
    if not mime:
        return {"path": str(raw_path), "error": f"unsupported image format: {candidate.name}"}
    return {
        "path": str(raw_path),
        "name": candidate.name,
        "mime": mime,
        "size": image_size(data, mime),
        "bytes": data,
        "data_uri": f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}",
    }


def prepare_views(evidence, base_dir):
    prepared = []
    seen_ids = set()
    for idx, item in enumerate(evidence.get("views") or (), 1):
        if not isinstance(item, dict):
            continue
        before = _read_image_entry(item.get("before"), base_dir)
        after = _read_image_entry(item.get("after"), base_dir)
        raw_id = re.sub(r"[^A-Za-z0-9_-]+", "-", str(item.get("id") or f"view-{idx}")).strip("-") or f"view-{idx}"
        view_id = raw_id if raw_id not in seen_ids else f"{raw_id}-{idx}"
        seen_ids.add(view_id)
        view = {
            "id": view_id,
            "title": str(item.get("title") or f"View {idx}"),
            "viewport": str(item.get("viewport") or ""),
            "before_label": str(item.get("before_label") or "BEFORE"),
            "after_label": str(item.get("after_label") or "AFTER"),
            "before": before,
            "after": after,
            "boxes": [],
            "changed_pct": None,
            "resized": False,
            "canvas_size": None,
            "diff_note": "",
        }
        manual_boxes = item.get("boxes")
        if before and after and not before.get("error") and not after.get("error"):
            bsize = before.get("size")
            asize = after.get("size")
            if before["mime"] == "image/png" and after["mime"] == "image/png":
                try:
                    diff = diff_png_boxes(before["bytes"], after["bytes"])
                    view["changed_pct"] = diff["changed_pct"]
                    view["resized"] = diff["resized"]
                    view["canvas_size"] = diff["canvas_size"]
                    if manual_boxes is None:
                        view["boxes"] = diff["boxes"]
                        if diff["truncated_boxes"]:
                            view["diff_note"] = f"showing top {len(diff['boxes'])} boxes ({diff['truncated_boxes']} smaller regions omitted)"
                except ValueError as exc:
                    view["diff_note"] = f"auto red-box diff skipped: {exc}"
            else:
                view["diff_note"] = "auto red-box diff skipped: only PNG pairs are diffed"
            if view["canvas_size"] is None and (bsize or asize):
                bw, bh = bsize or asize
                aw, ah = asize or bsize
                view["canvas_size"] = [max(bw, aw), max(bh, ah)]
        elif after and after.get("size"):
            view["canvas_size"] = list(after["size"])
        elif before and before.get("size"):
            view["canvas_size"] = list(before["size"])

        if isinstance(manual_boxes, list):
            view["boxes"] = [
                {
                    "x": int(b.get("x", 0)),
                    "y": int(b.get("y", 0)),
                    "w": max(1, int(b.get("w", 1))),
                    "h": max(1, int(b.get("h", 1))),
                    "type": str(b.get("type") or "Changed"),
                    "label": str(b.get("label") or f"Region {bidx}"),
                    "note": str(b.get("note") or ""),
                    "file": str(b.get("file") or ""),
                }
                for bidx, b in enumerate(manual_boxes, 1)
                if isinstance(b, dict)
            ]
        prepared.append(view)
    return prepared


def public_views(views):
    clean = []
    for v in views:
        copy = {k: val for k, val in v.items() if k not in ("before", "after")}
        for side in ("before", "after"):
            entry = v.get(side)
            copy[side] = (
                {k: val for k, val in entry.items() if k not in ("bytes", "data_uri")}
                if entry
                else None
            )
        clean.append(copy)
    return clean


def rubric_text():
    if not TEMPLATE_REVIEW.is_file():
        return ""
    text = TEMPLATE_REVIEW.read_text(encoding="utf-8")
    idx = text.find(RUBRIC_MARKER)
    return text[idx:].strip() if idx != -1 else text.strip()


def _as_list(value):
    if not value:
        return []
    return value if isinstance(value, list) else [value]


DIAGRAM_MAX_FILES = 60
STATUS_COLOR = {"A": "var(--ok)", "M": "var(--warn)", "D": "var(--bad)"}


def _diagram_groups(files):
    groups = {}
    for f in files:
        head, _, _ = f["path"].rpartition("/")
        groups.setdefault(head or ".", []).append(f)
    return sorted(groups.items())


def render_diagram_markdown(files):
    if not files:
        return ["_No files changed._"]
    lines = ["```text"]
    for d, items in _diagram_groups(files):
        lines.append(f"{d}/")
        for f in items[:DIAGRAM_MAX_FILES]:
            name = f["path"].rsplit("/", 1)[-1]
            lines.append(f"  {f['status']} {name}  +{f['ins']}/-{f['del']}  [{f['role']}]")
    lines.append("```")
    return lines


def render_diagram_html(files):
    if not files:
        return '<p class="muted small">No files changed.</p>'
    shown = sorted(files, key=lambda f: f["path"])[:DIAGRAM_MAX_FILES]
    hidden = len(files) - len(shown)
    peak = max(max(f["ins"], f["del"]) for f in shown) or 1
    row_h, left, bar_w, width = 22, 330, 200, 900
    parts = []
    y = 4
    last_dir = None
    for f in shown:
        d, _, name = f["path"].rpartition("/")
        if d != last_dir:
            parts.append(f'<text x="4" y="{y + 14}" class="dir" style="font:600 12px ui-monospace,monospace;fill:var(--muted)">{esc(d or ".")}/</text>')
            y += row_h
            last_dir = d
        color = STATUS_COLOR.get(f["status"], "var(--muted)")
        ins_w = f["ins"] / peak * bar_w
        del_w = f["del"] / peak * bar_w
        parts.append(
            f'<g><title>{esc(f["path"])} ({esc(f["status"])}, +{f["ins"]}/-{f["del"]}, {esc(f["role"])})</title>'
            f'<rect x="22" y="{y + 3}" width="14" height="14" rx="3" style="fill:{color}"/>'
            f'<text x="29" y="{y + 14}" text-anchor="middle" style="font:700 10px ui-monospace,monospace;fill:#fff">{esc(f["status"])}</text>'
            f'<text x="44" y="{y + 15}" style="font:12px ui-monospace,monospace;fill:var(--fg)">{esc(name)}</text>'
            f'<rect x="{left}" y="{y + 4}" width="{ins_w:.1f}" height="6" style="fill:var(--ok)"/>'
            f'<rect x="{left}" y="{y + 11}" width="{del_w:.1f}" height="6" style="fill:var(--bad)"/>'
            f'<text x="{left + bar_w + 10}" y="{y + 15}" style="font:11px ui-monospace,monospace;fill:var(--muted)">+{f["ins"]}/-{f["del"]} · {esc(f["role"])}</text></g>'
        )
        y += row_h
    height = y + 6
    more = f'<p class="muted small">+{hidden} more file(s) not drawn.</p>' if hidden else ""
    legend = (
        '<p class="small muted"><span class="badge ok">A added</span> <span class="badge warn">M modified</span> '
        '<span class="badge bad">D deleted</span> · green bar = insertions, red bar = deletions (scaled to the largest file).</p>'
    )
    return (
        f'{legend}<div class="frame"><svg class="shot" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="Changed files grouped by directory with insertion and deletion bars">{"".join(parts)}</svg></div>{more}'
    )


def render_markdown(result, title, ponytail_level, evidence=None, views=()):
    evidence = evidence or {}
    routing = evidence.get("routing") if isinstance(evidence.get("routing"), dict) else {}
    scorecard = evidence.get("scorecard") if isinstance(evidence.get("scorecard"), dict) else {}
    physical_tests = evidence.get("physical_tests") if isinstance(evidence.get("physical_tests"), list) else []
    encoding = evidence.get("encoding") if isinstance(evidence.get("encoding"), list) else []
    heading = title or f"{result['head_ref']} vs {result['base_ref']}"
    net = f"+{result['net_lines']}" if result["net_lines"] >= 0 else str(result["net_lines"])
    pstack = result["pstack_root"] or "not installed"
    mode = routing.get("mode") or "solo harness"
    playbook = routing.get("playbook") or "<fill: matched poteto-mode playbook>"
    skills = ", ".join(str(s) for s in _as_list(routing.get("skills"))) or "poteto-mode"
    ladder = routing.get("ladder") or "<fill: ponytail rung and reused code>"
    goal = evidence.get("goal") or ""
    lines = [
        f"# Validation report: {heading}",
        "",
        f"GATE: **{result['gate']}**",
        "",
    ]
    if goal:
        lines.extend([f"Goal: {goal}", ""])
    lines.extend(
        [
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
            f"| Visual views | {len(views)} |",
            "",
            "## 0. Routing (poteto-mode)",
            "",
            "| Field | Value |",
            "| --- | --- |",
            f"| Mode | {mode} |",
            f"| Playbook | {playbook} |",
            f"| Routed skills | {skills} |",
            f"| Ponytail ladder | {ladder} |",
            "",
            "## 1. Garden and shape signals",
            "",
            "| Role | Count |",
            "| --- | --- |",
        ]
    )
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
    lines.extend(["", "### Code change diagram", ""])
    lines.extend(render_diagram_markdown(result.get("files", [])))
    lines.extend(["", "## 3. Verification evidence", ""])
    if views:
        lines.extend(
            [
                "### Visual UI diff views",
                "",
                "| View | Viewport | Pixel delta | Red boxes | Details |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for v in views:
            delta = f"{v['changed_pct']}%" if v["changed_pct"] is not None else "n/a"
            note = v["diff_note"] or (
                "; ".join(f"{b['label']} ({b['x']},{b['y']},{b['w']}x{b['h']})" for b in v["boxes"])
                or "none"
            )
            lines.append(
                f"| {v['title']} | {v['viewport'] or '-'} | {delta} | {len(v['boxes'])} | {note.replace('|', '\\|')} |"
            )
        lines.append("")
    if physical_tests:
        lines.extend(["### Physical / manual test run", ""])
        if evidence.get("physical_env"):
            lines.append(f"Environment: {evidence['physical_env']}")
            lines.append("")
        lines.extend(
            [
                "| Step | Result | Evidence |",
                "| --- | --- | --- |",
            ]
        )
        for t in physical_tests:
            if not isinstance(t, dict):
                continue
            step = str(t.get("step", "")).replace("|", "\\|")
            res_text = str(t.get("result", "")).replace("|", "\\|")
            ev_text = str(t.get("evidence", "")).replace("|", "\\|")
            lines.append(f"| {step} | {res_text} | {ev_text} |")
        lines.append("")
    measured = ", ".join(str(x) for x in _as_list(evidence.get("measured"))) or "<command output, screenshot, trace, or proof>"
    inferred = ", ".join(str(x) for x in _as_list(evidence.get("inferred"))) or "<claims derived from code reading, not executed>"
    not_verified = ", ".join(str(x) for x in _as_list(evidence.get("not_verified"))) or "<gaps remaining>"
    shortcuts = ", ".join(str(x) for x in _as_list(evidence.get("shortcuts"))) or "<each deliberate simplification and when to upgrade>"
    surface = evidence.get("surface") or "<fill: unit / CLI / UI / runtime / property / formal>"
    lines.extend(
        [
            f"- Surface tested: {surface}",
            f"- Measured: {measured}",
            f"- Inferred: {inferred}",
            f"- Not verified: {not_verified}",
            f"- Shortcuts and limits: {shortcuts}",
            "",
            "## 4. Review scorecard",
            "",
        ]
    )
    if scorecard.get("dimensions"):
        lines.extend(["| Dimension | Score | Evidence |", "| --- | --- | --- |"])
        for d in scorecard["dimensions"]:
            if not isinstance(d, dict):
                continue
            lines.append(
                f"| {str(d.get('name', '')).replace('|', '\\|')} | {d.get('score', '')}/2 | {str(d.get('note', '')).replace('|', '\\|')} |"
            )
        lines.extend(
            [
                "",
                f"SCORE: {scorecard.get('score', '<sum>/16')}",
                f"LEAN: {scorecard.get('lean', '-0 lines possible')}",
                f"VERDICT: {scorecard.get('verdict', 'MERGE | FIX | REJECT')}",
                "FIX LIST:",
            ]
        )
        fixes = _as_list(scorecard.get("fix_list"))
        if fixes:
            for i, fx in enumerate(fixes, 1):
                lines.append(f"{i}. {fx}")
        else:
            lines.append("1. none")
    else:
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
        ]
    )
    if encoding:
        for row in encoding:
            if not isinstance(row, dict):
                continue
            lines.append(
                f"| {str(row.get('defect', '')).replace('|', '\\|')} | {str(row.get('level', '')).replace('|', '\\|')} | {str(row.get('rule', '')).replace('|', '\\|')} | {str(row.get('status', '')).replace('|', '\\|')} |"
            )
    else:
        lines.append("| <none or class> | <level> | <path> | <encoded or open> |")
    lines.append("")
    return "\n".join(lines)


def _render_image_pane(view, side):
    entry = view.get(side)
    label = view["before_label"] if side == "before" else view["after_label"]
    meta_extra = ""
    if side == "after" and view["changed_pct"] is not None:
        meta_extra = f'<span class="err">{esc(view["changed_pct"])}% changed · {len(view["boxes"])} box(es)</span>'
    elif entry and entry.get("size"):
        meta_extra = f'<span class="muted mono">{entry["size"][0]}×{entry["size"][1]}</span>'
    if not entry:
        return ""
    if entry.get("error"):
        body = f'<div class="missing">{esc(entry["error"])}</div>'
    else:
        sz = entry.get("size")
        cw, ch = view.get("canvas_size") or sz or [800, 450]
        iw, ih = sz or [cw, ch]
        overlay = ""
        if side == "after" and view["boxes"]:
            stroke_w = max(2, round(max(cw, ch) / 320))
            badge_w = max(20, round(max(cw, ch) / 30))
            badge_h = max(18, round(badge_w * 0.78))
            font_sz = max(12, round(badge_h * 0.72))
            parts = []
            for idx, b in enumerate(view["boxes"], 1):
                bid = f"box-{view['id']}-{idx}"
                by_tag = b["y"] - badge_h if b["y"] >= badge_h else b["y"]
                parts.append(
                    f'<rect id="{esc(bid)}" class="diff-rect" x="{b["x"]}" y="{b["y"]}" width="{b["w"]}" height="{b["h"]}" '
                    f'fill="rgba(220,38,38,0.10)" stroke="#dc2626" stroke-width="{stroke_w}" rx="3" />'
                    f'<rect x="{b["x"]}" y="{by_tag}" width="{badge_w}" height="{badge_h}" fill="#dc2626" rx="3" />'
                    f'<text x="{b["x"] + badge_w / 2:.1f}" y="{by_tag + badge_h * 0.74:.1f}" text-anchor="middle" '
                    f'font-size="{font_sz}" font-weight="700" font-family="system-ui,sans-serif" fill="#ffffff">{idx}</text>'
                )
            overlay = f'<g class="diff-overlay">{"".join(parts)}</g>'
        body = (
            f'<svg class="shot" viewBox="0 0 {cw} {ch}" role="img" aria-label="{esc(label)} screenshot for {esc(view["title"])}">'
            f'<image href="{entry["data_uri"]}" x="0" y="0" width="{iw}" height="{ih}" preserveAspectRatio="xMinYMin meet" />'
            f"{overlay}</svg>"
        )
    return (
        f'<div class="pane pane-{side}">'
        f'<div class="pane-head"><strong>{esc(label)}</strong>{meta_extra}</div>'
        f'<div class="frame">{body}</div></div>'
    )


def _render_views_html(views):
    if not views:
        return (
            '<div class="empty">No UI screenshots attached. Pass <code>--evidence evidence.json</code> '
            'with <code>views</code> (<code>before</code>/<code>after</code> PNG paths) to render visual diffs with red rectangles.</div>'
        )
    tabs = []
    panels = []
    for idx, v in enumerate(views):
        active_cls = " active" if idx == 0 else ""
        hidden_cls = "" if idx == 0 else " hidden"
        vp = f" ({v['viewport']})" if v["viewport"] else ""
        tabs.append(
            f'<button type="button" class="tab{active_cls}" data-view="{esc(v["id"])}">'
            f'{esc(v["title"])}{esc(vp)} · {len(v["boxes"])} box(es)</button>'
        )
        panes = _render_image_pane(v, "before") + _render_image_pane(v, "after")
        note = f'<p class="muted small">{esc(v["diff_note"])}</p>' if v["diff_note"] else ""
        rows = []
        for bidx, b in enumerate(v["boxes"], 1):
            bid = f"box-{v['id']}-{bidx}"
            rows.append(
                f'<tr class="box-row" data-target="{esc(bid)}">'
                f'<td><span class="num">{bidx}</span></td>'
                f'<td class="mono">{esc(b["type"])}</td>'
                f'<td class="mono muted">({b["x"]}, {b["y"]}, {b["w"]}×{b["h"]})</td>'
                f'<td>{esc(b["label"])}{(" — " + esc(b["note"])) if b["note"] else ""}</td>'
                f'<td class="mono muted">{esc(b.get("file") or "")}</td></tr>'
            )
        legend = (
            '<div class="scroll"><table><thead><tr><th>Box</th><th>Type</th><th>Bbox (x, y, w×h)</th>'
            '<th>Change</th><th>Source</th></tr></thead><tbody>'
            + "".join(rows)
            + "</tbody></table></div>"
            if rows
            else '<p class="muted small">No pixel differences above threshold.</p>'
        )
        grid_cls = "grid-2" if v.get("before") and v.get("after") else "grid-1"
        panels.append(
            f'<div class="view-panel{hidden_cls}" data-panel="{esc(v["id"])}">'
            f'<div class="{grid_cls} shot-grid">{panes}</div>{note}{legend}</div>'
        )
    return (
        '<div class="controls">'
        f'<div class="tabs">{"".join(tabs)}</div>'
        '<div class="modes">'
        '<button type="button" class="mode active" data-mode="split">Side-by-side</button>'
        '<button type="button" class="mode" data-mode="after">After</button>'
        '<button type="button" class="mode" data-mode="before">Before</button>'
        "</div>"
        '<label class="toggle"><input id="toggle-boxes" type="checkbox" checked /> Red rectangles</label>'
        "</div>"
        + "".join(panels)
    )


def render_html(result, title, ponytail_level, evidence=None, views=()):
    evidence = evidence or {}
    routing = evidence.get("routing") if isinstance(evidence.get("routing"), dict) else {}
    scorecard = evidence.get("scorecard") if isinstance(evidence.get("scorecard"), dict) else {}
    physical_tests = evidence.get("physical_tests") if isinstance(evidence.get("physical_tests"), list) else []
    encoding = evidence.get("encoding") if isinstance(evidence.get("encoding"), list) else []
    heading = title or f"{result['head_ref']} vs {result['base_ref']}"
    net = f"+{result['net_lines']}" if result["net_lines"] >= 0 else str(result["net_lines"])
    gate_cls = "ok" if result["gate"] == "GREEN" else "bad"
    verdict = scorecard.get("verdict") or "PENDING"
    score = scorecard.get("score") or "—/16"
    lean = scorecard.get("lean") or "—"
    goal_html = f'<p class="lead">{esc(evidence["goal"])}</p>' if evidence.get("goal") else ""
    skills = _as_list(routing.get("skills")) or ["poteto-mode"]
    skills_html = "".join(f'<li><code>{esc(s)}</code></li>' for s in skills)
    skipped_html = "".join(f'<li>{esc(s)}</li>' for s in _as_list(routing.get("skipped"))) or '<li class="muted">none recorded</li>'
    playbook = routing.get("playbook") or "Fill via --evidence routing.playbook"
    mode = routing.get("mode") or "solo harness"
    ladder = routing.get("ladder") or f"Ponytail {ponytail_level}"

    cmd_blocks = []
    for g in result["gates"]:
        if g.get("cmd"):
            st_cls = "ok" if g["passed"] else "bad"
            dur = f" · {g['duration_ms'] / 1000:.2f}s" if g.get("duration_ms") is not None else ""
            tail = "\n".join(g.get("tail") or ()) or "(no output)"
            cmd_blocks.append(
                '<div class="card-sub">'
                f'<div class="row-between"><strong>{esc(g["name"].split(":")[0])}</strong>'
                f'<span class="badge {st_cls}">{"PASS" if g["passed"] else "FAIL"} · exit {esc(g.get("exit_code"))}{esc(dur)}</span></div>'
                f'<div class="cmd mono">$ {esc(g["cmd"])}</div>'
                f'<details open><summary>Output tail</summary><pre class="log">{esc(tail)}</pre></details></div>'
            )
    auto_html = "".join(cmd_blocks) or '<div class="empty">No Check/Verify command output captured.</div>'

    if physical_tests:
        p_rows = []
        for t in physical_tests:
            if not isinstance(t, dict):
                continue
            r_val = str(t.get("result", ""))
            r_cls = "ok" if r_val.upper() in ("PASS", "OK", "VERIFIED") else ("bad" if r_val.upper() in ("FAIL", "BLOCKED") else "warn")
            p_rows.append(
                f'<tr><td>{esc(t.get("step", ""))}</td>'
                f'<td><span class="badge {r_cls}">{esc(r_val)}</span></td>'
                f'<td class="mono muted">{esc(t.get("evidence", ""))}</td></tr>'
            )
        env_html = f'<p class="muted small">Environment: {esc(evidence["physical_env"])}</p>' if evidence.get("physical_env") else ""
        phys_html = (
            f'{env_html}<div class="scroll"><table><thead><tr><th>Step</th><th>Result</th><th>Evidence</th></tr></thead>'
            f'<tbody>{"".join(p_rows)}</tbody></table></div>'
        )
    else:
        phys_html = '<div class="empty">No physical/manual test run recorded. Add <code>physical_tests</code> in <code>--evidence</code>.</div>'

    notes_html = (
        '<ul class="notes">'
        f'<li><strong>Measured:</strong> {esc(", ".join(str(x) for x in _as_list(evidence.get("measured"))) or "See gates and command tails above")}</li>'
        f'<li><strong>Inferred:</strong> {esc(", ".join(str(x) for x in _as_list(evidence.get("inferred"))) or "none recorded")}</li>'
        f'<li><strong>Not verified:</strong> {esc(", ".join(str(x) for x in _as_list(evidence.get("not_verified"))) or "none recorded")}</li>'
        f'<li><strong>Shortcuts &amp; limits:</strong> {esc(", ".join(str(x) for x in _as_list(evidence.get("shortcuts"))) or "none recorded")}</li>'
        "</ul>"
    )

    gate_rows = "".join(
        f'<tr><td class="mono {"ok-txt" if g["passed"] else "bad-txt"}">{"pass" if g["passed"] else "FAIL"}</td>'
        f'<td>{esc(g["name"])}'
        + (f'<pre class="log compact">{esc(chr(10).join(g["lines"]))}</pre>' if not g["passed"] and g["lines"] else "")
        + "</td></tr>"
        for g in result["gates"]
    )
    role_rows = "".join(
        f'<span>{esc(k)}</span><span class="right mono">{v}</span>'
        for k, v in result["roles"].items()
    )
    sig_html = (
        "".join(f'<li><code>{esc(s["code"])}</code>: {esc(s["message"])}</li>' for s in result["signals"])
        if result["signals"]
        else '<li class="ok-txt">none</li>'
    )

    if scorecard.get("dimensions"):
        s_rows = "".join(
            f'<tr><td>{esc(d.get("name", ""))}</td><td class="mono">{esc(d.get("score", ""))}/2</td>'
            f'<td class="muted">{esc(d.get("note", ""))}</td></tr>'
            for d in scorecard["dimensions"]
            if isinstance(d, dict)
        )
        fixes = _as_list(scorecard.get("fix_list"))
        fix_html = "".join(f'<li>{esc(f)}</li>' for f in fixes) or '<li class="muted">none</li>'
        score_html = (
            f'<div class="scroll"><table><thead><tr><th>Dimension</th><th>Score</th><th>Concrete case</th></tr></thead>'
            f'<tbody>{s_rows}</tbody></table></div>'
            f'<div class="card-sub mono small">SCORE: {esc(score)} · LEAN: {esc(lean)} · VERDICT: {esc(verdict)}'
            f'<ul class="plain">{fix_html}</ul></div>'
        )
    else:
        score_html = f'<pre class="log">{esc(rubric_text() or "VERDICT: <MERGE | FIX | REJECT>")}</pre>'

    if encoding:
        enc_rows = "".join(
            f'<tr><td>{esc(r.get("defect", ""))}</td><td class="mono muted">{esc(r.get("level", ""))}</td>'
            f'<td class="mono">{esc(r.get("rule", ""))}</td><td class="mono">{esc(r.get("status", ""))}</td></tr>'
            for r in encoding
            if isinstance(r, dict)
        )
    else:
        enc_rows = '<tr><td colspan="4" class="muted">No defects recorded yet.</td></tr>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Validation Report — {esc(heading)}</title>
<style>
:root {{
  --bg: #f6f7f9; --card: #ffffff; --sub: #f0f2f5; --border: #d8dde6;
  --fg: #18202c; --muted: #5a6577; --accent: #2563eb;
  --ok: #15803d; --ok-bg: #dcfce7; --bad: #b91c1c; --bad-bg: #fee2e2;
  --warn: #a16207; --warn-bg: #fef3c7; --red: #dc2626;
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --bg: #0f1218; --card: #161b24; --sub: #1c2330; --border: #2a3444;
    --fg: #e7ebf2; --muted: #98a4b8; --accent: #60a5fa;
    --ok: #4ade80; --ok-bg: rgba(34,197,94,0.16); --bad: #f87171; --bad-bg: rgba(239,68,68,0.16);
    --warn: #fbbf24; --warn-bg: rgba(245,158,11,0.16); --red: #ef4444;
  }}
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font: 14px/1.45 system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--fg); }}
.wrap {{ max-width: 1120px; margin: 0 auto; padding: 20px 16px 40px; display: grid; gap: 18px; }}
.card {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 18px; display: grid; gap: 14px; }}
.card-sub {{ background: var(--sub); border: 1px solid var(--border); border-radius: 8px; padding: 12px; display: grid; gap: 8px; min-width: 0; }}
.head {{ display: flex; flex-wrap: wrap; justify-content: space-between; gap: 12px; align-items: flex-start; }}
h1 {{ margin: 4px 0; font-size: 20px; }}
h2 {{ margin: 0; font-size: 16px; }}
.eyebrow {{ font: 12px ui-monospace, monospace; color: var(--muted); text-transform: uppercase; letter-spacing: .04em; }}
.lead {{ margin: 4px 0 0; color: var(--muted); }}
.badges {{ display: flex; flex-wrap: wrap; gap: 8px; }}
.badge {{ display: inline-flex; align-items: center; border-radius: 6px; padding: 3px 8px; font: 600 12px/1.2 ui-monospace, monospace; border: 1px solid var(--border); background: var(--sub); }}
.badge.ok {{ color: var(--ok); background: var(--ok-bg); border-color: var(--ok); }}
.badge.bad {{ color: var(--bad); background: var(--bad-bg); border-color: var(--bad); }}
.badge.warn {{ color: var(--warn); background: var(--warn-bg); border-color: var(--warn); }}
.meta {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; border-top: 1px solid var(--border); padding-top: 12px; font-size: 12px; }}
.meta b {{ display: block; color: var(--muted); font-weight: 500; }}
.mono {{ font-family: ui-monospace, SFMono-Regular, monospace; }}
.muted {{ color: var(--muted); }}
.small {{ font-size: 12px; }}
.err {{ color: var(--bad); font: 600 12px ui-monospace, monospace; }}
.ok-txt {{ color: var(--ok); font-weight: 600; }}
.bad-txt {{ color: var(--bad); font-weight: 600; }}
.grid-3 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }}
.grid-2 {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }}
.grid-1 {{ display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; }}
.gate-grid {{ display: grid; grid-template-columns: minmax(0, 2fr) minmax(220px, 1fr); gap: 12px; }}
@media (max-width: 780px) {{ .grid-2, .gate-grid {{ grid-template-columns: minmax(0, 1fr); }} }}
.controls {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between; border-bottom: 1px solid var(--border); padding-bottom: 10px; }}
.tabs, .modes {{ display: flex; flex-wrap: wrap; gap: 6px; }}
button.tab, button.mode {{ border: 1px solid var(--border); background: var(--sub); color: var(--muted); border-radius: 6px; padding: 5px 10px; font-size: 12px; cursor: pointer; }}
button.tab.active, button.mode.active {{ color: var(--fg); border-color: var(--accent); background: var(--card); font-weight: 600; }}
.toggle {{ display: inline-flex; align-items: center; gap: 6px; font-size: 12px; cursor: pointer; border: 1px solid var(--border); border-radius: 6px; padding: 5px 10px; background: var(--sub); }}
.pane {{ background: var(--sub); border: 1px solid var(--border); border-radius: 8px; padding: 10px; display: grid; gap: 8px; min-width: 0; }}
.pane-head, .row-between {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 6px; font-size: 12px; }}
.frame {{ border: 1px solid var(--border); border-radius: 6px; background: var(--bg); overflow: auto; }}
svg.shot {{ width: 100%; height: auto; display: block; }}
.missing {{ padding: 24px; text-align: center; color: var(--bad); font-size: 12px; }}
.diff-rect {{ transition: stroke-width 150ms ease, filter 150ms ease; }}
.diff-rect.active-highlight {{ stroke-width: 6; filter: drop-shadow(0 0 8px rgba(220,38,38,0.75)); }}
body.hide-boxes .diff-overlay {{ opacity: 0; pointer-events: none; }}
.hidden {{ display: none !important; }}
.scroll {{ overflow-x: auto; }}
table {{ width: 100%; border-collapse: collapse; font-size: 12px; text-align: left; }}
th, td {{ padding: 7px 8px; border-bottom: 1px solid var(--border); vertical-align: top; }}
th {{ color: var(--muted); font-weight: 600; }}
tr.box-row {{ cursor: pointer; }}
tr.box-row:hover {{ background: var(--sub); }}
.num {{ display: inline-flex; align-items: center; justify-content: center; width: 20px; height: 20px; border-radius: 4px; background: var(--red); color: #fff; font-weight: 700; }}
.cmd {{ background: var(--bg); border: 1px solid var(--border); border-radius: 6px; padding: 7px 9px; font-size: 12px; overflow-x: auto; }}
pre.log {{ margin: 6px 0 0; padding: 10px; background: var(--bg); border: 1px solid var(--border); border-radius: 6px; font: 12px/1.45 ui-monospace, monospace; overflow-x: auto; white-space: pre-wrap; }}
pre.log.compact {{ margin-top: 6px; }}
.roles {{ display: grid; grid-template-columns: 1fr auto; gap: 4px 12px; font-size: 12px; }}
.right {{ text-align: right; }}
ul.notes, ul.plain {{ margin: 0; padding-left: 18px; font-size: 12px; display: grid; gap: 4px; }}
.empty {{ padding: 14px; border: 1px dashed var(--border); border-radius: 8px; color: var(--muted); font-size: 12px; }}
code {{ font-family: ui-monospace, monospace; font-size: 12px; }}
</style>
</head>
<body>
<div class="wrap">
  <header class="card">
    <div class="head">
      <div>
        <div class="eyebrow">pstack-ponytail · User Validation Report</div>
        <h1>{esc(heading)}</h1>
        {goal_html}
      </div>
      <div class="badges">
        <span class="badge {gate_cls}">GATE {esc(result['gate'])}</span>
        <span class="badge">VERDICT: {esc(verdict)}</span>
        <span class="badge">SCORE {esc(score)}</span>
        <span class="badge">LEAN {esc(lean)}</span>
      </div>
    </div>
    <div class="meta">
      <div><b>Base</b><span class="mono">{esc(result['base_ref'])} ({esc(result['base_sha'][:8])})</span></div>
      <div><b>Head</b><span class="mono">{esc(result['head_ref'])} ({esc(result['head_sha'][:8] if result['head_sha'] else 'worktree')})</span></div>
      <div><b>Diffstat</b><span class="mono">+{result['insertions']} / -{result['deletions']} (net {net})</span></div>
      <div><b>Files</b><span class="mono">{result['files_changed']} files ({result['commits']} commits)</span></div>
      <div><b>UI Views</b><span class="mono">{len(views)} view(s)</span></div>
      <div><b>Ponytail</b><span class="mono">{esc(ponytail_level)}</span></div>
    </div>
  </header>

  <section class="card">
    <h2>0. Routing (poteto-mode)</h2>
    <div class="grid-3">
      <div class="card-sub"><div class="small"><strong>Playbook &amp; Mode</strong></div><div class="mono small">{esc(playbook)}</div><div class="muted small">{esc(mode)} · pstack: <code>{esc(result['pstack_root'] or 'not installed')}</code></div></div>
      <div class="card-sub"><div class="small"><strong>Routed Skills</strong></div><ul class="plain">{skills_html}</ul></div>
      <div class="card-sub"><div class="small"><strong>Ponytail Ladder</strong></div><div class="small">{esc(ladder)}</div><ul class="plain muted">{skipped_html}</ul></div>
    </div>
  </section>

  <section class="card">
    <h2>0b. Code Change Diagram</h2>
    {render_diagram_html(result.get("files", []))}
  </section>

  <section class="card">
    <h2>1. Visual UI Diff Views (Red Rectangles)</h2>
    {_render_views_html(views)}
  </section>

  <section class="card">
    <h2>2. Automated &amp; Physical Test Runs</h2>
    <div class="grid-2">
      <div class="card-sub"><strong>Automated Test Runs</strong>{auto_html}</div>
      <div class="card-sub"><strong>Physical / Manual Test Run</strong>{phys_html}</div>
    </div>
    {notes_html}
  </section>

  <section class="card">
    <h2>3. Deterministic Validation Gates &amp; Garden Signals</h2>
    <div class="gate-grid">
      <div class="scroll"><table><thead><tr><th>Status</th><th>Gate</th></tr></thead><tbody>{gate_rows}</tbody></table></div>
      <div class="card-sub"><strong>Role Counts</strong><div class="roles">{role_rows}</div><strong>Signals</strong><ul class="plain small">{sig_html}</ul></div>
    </div>
  </section>

  <section class="card">
    <h2>4. Review Scorecard</h2>
    {score_html}
    <h2>5. Defect-to-Check Encoding</h2>
    <div class="scroll"><table><thead><tr><th>Defect class</th><th>Highest level</th><th>Enforcing file or rule</th><th>Status</th></tr></thead><tbody>{enc_rows}</tbody></table></div>
  </section>
</div>
<script>
const tabs = document.querySelectorAll('.tab');
const panels = document.querySelectorAll('.view-panel');
const modes = document.querySelectorAll('.mode');
const toggleBoxes = document.getElementById('toggle-boxes');
let mode = 'split';
function applyMode() {{
  document.querySelectorAll('.shot-grid').forEach((grid) => {{
    const before = grid.querySelector('.pane-before');
    const after = grid.querySelector('.pane-after');
    if (!before || !after) return;
    grid.classList.toggle('grid-2', mode === 'split');
    grid.classList.toggle('grid-1', mode !== 'split');
    before.classList.toggle('hidden', mode === 'after');
    after.classList.toggle('hidden', mode === 'before');
  }});
  modes.forEach((b) => b.classList.toggle('active', b.dataset.mode === mode));
}}
tabs.forEach((btn) => btn.addEventListener('click', () => {{
  const id = btn.dataset.view;
  tabs.forEach((t) => t.classList.toggle('active', t.dataset.view === id));
  panels.forEach((p) => p.classList.toggle('hidden', p.dataset.panel !== id));
}}));
modes.forEach((btn) => btn.addEventListener('click', () => {{ mode = btn.dataset.mode; applyMode(); }}));
if (toggleBoxes) {{
  toggleBoxes.addEventListener('change', () => document.body.classList.toggle('hide-boxes', !toggleBoxes.checked));
}}
document.querySelectorAll('.box-row').forEach((row) => row.addEventListener('click', () => {{
  const rect = document.getElementById(row.dataset.target);
  if (!rect) return;
  if (toggleBoxes && !toggleBoxes.checked) {{ toggleBoxes.checked = true; document.body.classList.remove('hide-boxes'); }}
  if (mode === 'before') {{ mode = 'split'; applyMode(); }}
  document.querySelectorAll('.diff-rect').forEach((r) => r.classList.remove('active-highlight'));
  rect.classList.add('active-highlight');
  setTimeout(() => rect.classList.remove('active-highlight'), 1800);
}}));
</script>
</body>
</html>"""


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
    report_p.add_argument("--evidence", default=None)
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
        evidence_path = Path(args.evidence).resolve() if args.evidence else None
        evidence = load_evidence(evidence_path)
        views = prepare_views(evidence, evidence_path.parent if evidence_path else repo)
        raw_out = Path(args.out) if args.out else default_report_path(repo, refs["head_ref"])
        report_path = raw_out.with_suffix(".md") if raw_out.suffix == ".html" else raw_out
        html_path = report_path.with_suffix(".html")
        report_path.parent.mkdir(parents=True, exist_ok=True)
        markdown = render_markdown(result, args.title, args.ponytail, evidence, views)
        html_doc = render_html(result, args.title, args.ponytail, evidence, views)
        report_path.write_text(markdown, encoding="utf-8")
        html_path.write_text(html_doc, encoding="utf-8")
        result["report_path"] = str(report_path)
        result["html_report_path"] = str(html_path)
        result["ponytail"] = args.ponytail
        result["views"] = public_views(views)
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print_gates_text(result)
            print(f"report: {report_path}")
            print(f"html: {html_path}")
    elif args.json:
        print(json.dumps(result, indent=2))
    else:
        print_gates_text(result)

    return 0 if result["gate"] == "GREEN" else 1


if __name__ == "__main__":
    sys.exit(main())
