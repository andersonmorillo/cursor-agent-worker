import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import gates


def run_cmd(cwd, *args):
    return subprocess.run(
        args,
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


def init_repo(root):
    run_cmd(root, "git", "init", "-b", "main")
    run_cmd(root, "git", "config", "user.email", "test@example.com")
    run_cmd(root, "git", "config", "user.name", "Test")
    (root / "app.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    (root / "package.json").write_text(
        json.dumps({"name": "demo", "dependencies": {"existing": "1.0.0"}}),
        encoding="utf-8",
    )
    run_cmd(root, "git", "add", ".")
    run_cmd(root, "git", "commit", "-m", "init")


def gate_map(result):
    return {g["name"].split(":")[0].split(" (")[0]: g for g in result["gates"]}


def _png_chunk(ctype, data):
    crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)


def make_png(width, height, pixels, color_type=6, filter_type=0, interlace=0, palette=None):
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    raw = bytearray()
    prev = bytearray(width * bpp)
    for y in range(height):
        row = bytearray()
        for x in range(width):
            row.extend(pixels(x, y))
        raw.append(filter_type)
        if filter_type == 0:
            raw.extend(row)
        elif filter_type == 1:
            raw.extend((row[i] - (row[i - bpp] if i >= bpp else 0)) & 255 for i in range(len(row)))
        elif filter_type == 2:
            raw.extend((row[i] - prev[i]) & 255 for i in range(len(row)))
        elif filter_type == 3:
            raw.extend(
                (row[i] - (((row[i - bpp] if i >= bpp else 0) + prev[i]) >> 1)) & 255
                for i in range(len(row))
            )
        elif filter_type == 4:
            raw.extend(
                (
                    row[i]
                    - gates._paeth(
                        row[i - bpp] if i >= bpp else 0,
                        prev[i],
                        prev[i - bpp] if i >= bpp else 0,
                    )
                )
                & 255
                for i in range(len(row))
            )
        prev = row
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, interlace)
    parts = [gates.PNG_SIG, _png_chunk(b"IHDR", ihdr)]
    if palette is not None:
        parts.append(_png_chunk(b"PLTE", b"".join(bytes(c) for c in palette)))
    parts.append(_png_chunk(b"IDAT", zlib.compress(bytes(raw))))
    parts.append(_png_chunk(b"IEND", b""))
    return b"".join(parts)


class GatesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        init_repo(self.repo)

    def tearDown(self):
        self.tmp.cleanup()

    def test_clean_change_passes_and_emits_signals(self):
        (self.repo / "app.py").write_text(
            "def greet(name):\n    return f'hi {name}'\n", encoding="utf-8"
        )
        refs = gates.resolve_refs(self.repo, None, None)
        res = gates.evaluate(self.repo, refs, ["app.py"], set(), "true", "true")
        self.assertEqual(res["gate"], "GREEN")
        self.assertEqual(res["roles"]["source"], 1)
        self.assertEqual(res["roles"]["test"], 0)
        codes = {s["code"] for s in res["signals"]}
        self.assertIn("source-without-test", codes)
        self.assertNotIn("no-verify-run", codes)

    def test_scope_handles_spaces_and_rejects_outside(self):
        (self.repo / "dir with space").mkdir()
        (self.repo / "dir with space" / "ok file.py").write_text("x = 1\n", encoding="utf-8")
        (self.repo / "other.py").write_text("y = 2\n", encoding="utf-8")
        refs = gates.resolve_refs(self.repo, None, None)
        res = gates.evaluate(self.repo, refs, ["dir with space/"], set(), "true", "")
        self.assertEqual(res["gate"], "RED")
        scope_gate = res["gates"][0]
        self.assertFalse(scope_gate["passed"])
        self.assertEqual(scope_gate["lines"], ["outside Owns: other.py"])

    def test_deps_gate_checks_package_json_and_other_manifests(self):
        (self.repo / "package.json").write_text(
            json.dumps(
                {"name": "demo", "dependencies": {"existing": "1.0.0", "extra": "2.0.0"}}
            ),
            encoding="utf-8",
        )
        refs = gates.resolve_refs(self.repo, None, None)
        blocked = gates.evaluate(self.repo, refs, [], set(), "true", "")
        self.assertEqual(blocked["gate"], "RED")
        self.assertIn("extra", blocked["gates"][0]["lines"][0])

        allowed = gates.evaluate(self.repo, refs, [], {"extra"}, "true", "")
        self.assertEqual(allowed["gate"], "GREEN")

        (self.repo / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")
        refs = gates.resolve_refs(self.repo, None, None)
        other_blocked = gates.evaluate(self.repo, refs, [], set(), "true", "")
        self.assertEqual(other_blocked["gate"], "RED")
        self.assertTrue(any("pyproject.toml" in line for line in other_blocked["gates"][0]["lines"]))

        other_allowed = gates.evaluate(self.repo, refs, [], {"extra"}, "true", "")
        self.assertEqual(other_allowed["gate"], "GREEN")
        manifest_sig = next(s for s in other_allowed["signals"] if s["code"] == "manifest-changed")
        self.assertIn("not package-diffed", manifest_sig["message"])

    def test_blocks_docs_comments_suppressions_leftovers_without_false_hits(self):
        (self.repo / "NOTES.md").write_text("note\n", encoding="utf-8")
        (self.repo / "ok.sh").write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8")
        (self.repo / "style.css").write_text("a { color: #fff; }\n", encoding="utf-8")
        (self.repo / "bad.py").write_text(
            "\n".join(
                [
                    "x = 1 # trailing",
                    "y = 2  # type: ignore",
                    "z = 3",
                    "marker = '+++ b/fake.py'",
                    "def f():",
                    "    breakpoint()",
                    "    return z",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        refs = gates.resolve_refs(self.repo, None, None)
        res = gates.evaluate(self.repo, refs, [], set(), "true", "")
        self.assertEqual(res["gate"], "RED")
        by_name = gate_map(res)
        self.assertFalse(by_name["no documentation written into the repo"]["passed"])
        self.assertFalse(by_name["no comments added"]["passed"])
        self.assertFalse(by_name["no lint/type suppressions added"]["passed"])
        self.assertFalse(by_name["no TODO/FIXME/debug leftovers"]["passed"])
        comment_lines = "\n".join(by_name["no comments added"]["lines"])
        self.assertIn("bad.py: x = 1 # trailing", comment_lines)
        self.assertNotIn("ok.sh", comment_lines)
        self.assertNotIn("style.css", comment_lines)
        self.assertNotIn("fake.py", "\n".join(g["name"] for g in res["gates"]))

    def test_scan_added_lines_ignores_plus_plus_plus_inside_hunk(self):
        diff = "\n".join(
            [
                "diff --git a/sample.py b/sample.py",
                "--- a/sample.py",
                "+++ b/sample.py",
                "@@ -1,0 +1,2 @@",
                "++++ b/other.md",
                "+x = 1",
            ]
        )
        comments, suppressions, leftovers = gates.scan_added_lines(diff)
        self.assertEqual(comments, [])
        self.assertEqual(suppressions, [])
        self.assertEqual(leftovers, [])

    def test_check_required_and_verify_failure_turns_red(self):
        refs = gates.resolve_refs(self.repo, None, None)
        missing = gates.evaluate(self.repo, refs, [], set(), "", "")
        self.assertEqual(missing["gate"], "RED")
        self.assertFalse(gate_map(missing)["Check command given"]["passed"])

        bad_verify = gates.evaluate(self.repo, refs, [], set(), "true", "false")
        self.assertEqual(bad_verify["gate"], "RED")
        self.assertTrue(gate_map(bad_verify)["Check exits 0"]["passed"])
        self.assertFalse(gate_map(bad_verify)["Verify exits 0"]["passed"])

    def test_report_branch_runs_in_detached_worktree_and_writes_outside_tree(self):
        run_cmd(self.repo, "git", "checkout", "-b", "feat")
        (self.repo / "tests").mkdir()
        (self.repo / "app.py").write_text("def greet():\n    return 'yo'\n", encoding="utf-8")
        (self.repo / "tests" / "test_app.py").write_text(
            "import app\nassert app.greet() == 'yo'\n", encoding="utf-8"
        )
        run_cmd(self.repo, "git", "add", ".")
        run_cmd(self.repo, "git", "commit", "-m", "feat")
        run_cmd(self.repo, "git", "checkout", "main")

        brief = self.repo / ".git" / "brief.md"
        brief.write_text(
            "Owns: app.py tests/\nCheck: PYTHONPATH=. python3 tests/test_app.py\nDeps: none\n",
            encoding="utf-8",
        )
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPT_DIR / "gates.py"),
                "report",
                "--repo",
                str(self.repo),
                "--base",
                "main",
                "--head",
                "feat",
                "--brief",
                str(brief),
                "--ponytail",
                "ultra",
                "--json",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["gate"], "GREEN")
        self.assertEqual(payload["commits"], 1)
        self.assertEqual(payload["roles"]["source"], 1)
        self.assertEqual(payload["roles"]["test"], 1)
        self.assertEqual(payload["ponytail"], "ultra")
        report_path = Path(payload["report_path"])
        self.assertTrue(report_path.is_file())
        self.assertIn(".git/pstack-ponytail/reports/feat/report.md", str(report_path))
        content = report_path.read_text(encoding="utf-8")
        self.assertIn("## 0. Routing (poteto-mode)", content)
        self.assertIn("## 1. Garden and shape signals", content)
        self.assertIn("## 2. Deterministic validation gates", content)
        self.assertIn("## 3. Verification evidence", content)
        self.assertIn("## 4. Review scorecard", content)
        self.assertIn("SCORE: <sum>/16", content)
        self.assertIn("## 5. Defect-to-check encoding", content)
        html_path = Path(payload["html_report_path"])
        self.assertTrue(html_path.is_file())
        self.assertEqual(html_path, report_path.with_suffix(".html"))
        html_text = html_path.read_text(encoding="utf-8")
        self.assertIn("0. Routing (poteto-mode)", html_text)
        self.assertIn("1. Visual UI Diff Views", html_text)
        self.assertIn("2. Automated &amp; Physical Test Runs", html_text)
        self.assertEqual(run_cmd(self.repo, "git", "branch", "--show-current").stdout.strip(), "main")
        self.assertEqual(run_cmd(self.repo, "git", "status", "--short").stdout.strip(), "")
        worktrees = run_cmd(self.repo, "git", "worktree", "list").stdout.strip().splitlines()
        self.assertEqual(len(worktrees), 1)

    def test_find_pstack_picks_newest_version(self):
        fake_home = self.repo / "home"
        for ver in ("1.2.0", "1.10.0", "1.9.0"):
            target = (
                fake_home
                / ".claude"
                / "plugins"
                / "cache"
                / "org"
                / "pstack"
                / ver
                / "skills"
                / "poteto-mode"
            )
            target.mkdir(parents=True)
            (target / "SKILL.md").write_text("poteto", encoding="utf-8")
        with patch.object(Path, "home", return_value=fake_home):
            found = gates.find_pstack()
        self.assertTrue(found.endswith("/pstack/1.10.0"))

        empty_home = self.repo / "empty-home"
        empty_home.mkdir()
        with patch.object(Path, "home", return_value=empty_home):
            self.assertIsNone(gates.find_pstack())

    def test_report_fetches_pr_ref_from_origin(self):
        origin = Path(self.tmp.name + "-origin")
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(origin)], check=False))
        run_cmd(self.repo, "git", "clone", "--bare", str(self.repo), str(origin))
        run_cmd(self.repo, "git", "remote", "add", "origin", str(origin))
        run_cmd(self.repo, "git", "checkout", "-b", "pr-branch")
        (self.repo / "app.py").write_text("def greet():\n    return 'pr'\n", encoding="utf-8")
        run_cmd(self.repo, "git", "add", "app.py")
        run_cmd(self.repo, "git", "commit", "-m", "pr change")
        run_cmd(self.repo, "git", "push", "origin", "HEAD:refs/pull/7/head")
        run_cmd(self.repo, "git", "checkout", "main")
        with patch.object(gates.shutil, "which", return_value=None):
            refs = gates.resolve_refs(self.repo, None, "#7")
        self.assertEqual(refs["base_ref"], "main")
        self.assertEqual(refs["head_ref"], "refs/pstack-ponytail/pr-7")
        res = gates.evaluate(self.repo, refs, [], set(), "true", "")
        self.assertEqual(res["gate"], "GREEN")
        self.assertEqual(res["commits"], 1)

    def test_no_cursor_runner_references_remain(self):
        skill_root = SCRIPT_DIR.parent
        self.assertFalse((skill_root / "scripts" / "fleet.sh").exists())
        for rel in ("scripts/gates.py", "templates/brief.md", "templates/pr-review.md"):
            text = (skill_root / rel).read_text(encoding="utf-8")
            self.assertNotIn("cursor-agent", text)
            self.assertNotIn("fleet.sh", text)
            self.assertNotIn("grok-4.7", text)
            self.assertNotIn("composer-2.5", text)

    def test_code_change_diagram_renders_in_html_and_markdown(self):
        files = [
            {"path": "src/a.py", "status": "A", "ins": 10, "del": 0, "role": "source"},
            {"path": "src/<b>.py", "status": "M", "ins": 3, "del": 5, "role": "source"},
        ]
        html = gates.render_diagram_html(files)
        self.assertIn("<svg", html)
        self.assertNotIn("<b>.py", html)
        self.assertIn("&lt;b&gt;.py", html)
        md = "\n".join(gates.render_diagram_markdown(files))
        self.assertIn("A a.py  +10/-0", md)
        self.assertIn("No files", gates.render_diagram_html([]))

    def test_diff_png_boxes_detects_regions_filters_and_resizes(self):
        base = make_png(80, 60, lambda x, y: (240, 240, 240, 255), color_type=6, filter_type=0)
        same = make_png(80, 60, lambda x, y: (240, 240, 240, 255), color_type=6, filter_type=4)
        self.assertEqual(gates.diff_png_boxes(base, same)["boxes"], [])
        self.assertEqual(gates.diff_png_boxes(base, same)["changed_pct"], 0.0)

        jitter = make_png(80, 60, lambda x, y: (245, 240, 240, 255), color_type=6, filter_type=1)
        self.assertEqual(gates.diff_png_boxes(base, jitter)["boxes"], [])

        def two_regions(x, y):
            if 4 <= x <= 14 and 4 <= y <= 10:
                return (20, 40, 200, 255)
            if 55 <= x <= 70 and 40 <= y <= 52:
                return (200, 30, 30, 255)
            return (240, 240, 240, 255)

        changed = make_png(80, 60, two_regions, color_type=6, filter_type=3)
        diff = gates.diff_png_boxes(base, changed)
        self.assertEqual(len(diff["boxes"]), 2)
        self.assertLess(diff["boxes"][0]["y"], diff["boxes"][1]["y"])
        self.assertFalse(diff["resized"])
        self.assertGreater(diff["changed_pct"], 0.0)
        self.assertLessEqual(diff["boxes"][0]["x"], 4)
        self.assertGreaterEqual(diff["boxes"][0]["x"] + diff["boxes"][0]["w"] - 1, 14)

        rgb = make_png(20, 20, lambda x, y: (10, 20, 30), color_type=2, filter_type=2)
        gray = make_png(20, 20, lambda x, y: (200,), color_type=0, filter_type=0)
        idx = make_png(
            20,
            20,
            lambda x, y: (1 if x < 5 and y < 5 else 0,),
            color_type=3,
            palette=[(200, 200, 200), (10, 10, 10)],
        )
        self.assertEqual(len(gates.diff_png_boxes(gray, idx)["boxes"]), 1)
        self.assertGreater(gates.diff_png_boxes(rgb, gray)["changed_pct"], 99.0)

        taller = make_png(80, 80, lambda x, y: (240, 240, 240, 255), color_type=6, filter_type=0)
        resized = gates.diff_png_boxes(base, taller)
        self.assertTrue(resized["resized"])
        self.assertEqual(resized["canvas_size"], [80, 80])
        self.assertEqual(len(resized["boxes"]), 1)

        interlaced = make_png(8, 8, lambda x, y: (0, 0, 0, 255), interlace=1)
        with self.assertRaises(ValueError):
            gates.decode_png(interlaced)

    def test_report_with_evidence_renders_visual_html_physical_runs_and_escapes_xss(self):
        ev_dir = self.repo / ".git" / "ev"
        ev_dir.mkdir(parents=True)
        before_png = make_png(64, 48, lambda x, y: (250, 250, 250, 255))
        after_png = make_png(
            64,
            48,
            lambda x, y: (15, 90, 220, 255) if 10 <= x <= 30 and 8 <= y <= 20 else (250, 250, 250, 255),
        )
        (ev_dir / "before.png").write_bytes(before_png)
        (ev_dir / "after.png").write_bytes(after_png)
        (ev_dir / "interlaced.png").write_bytes(make_png(8, 8, lambda x, y: (0, 0, 0, 255), interlace=1))

        evidence = {
            "goal": "Ship banner <script>alert(1)</script>",
            "routing": {
                "mode": "solo harness",
                "playbook": "UI Feature & Visual Proof <img src=x onerror=alert(2)>",
                "skills": ["poteto-mode", "principle-prove-it-works"],
                "skipped": ["Dismiss state"],
                "ladder": "full (rung 2)",
            },
            "views": [
                {
                    "id": "desktop",
                    "title": "/settings/billing",
                    "viewport": "1280x720",
                    "before": "before.png",
                    "after": "after.png",
                },
                {
                    "id": "desktop",
                    "title": "/checkout/confirm",
                    "before": "before.png",
                    "after": "after.png",
                    "boxes": [{"x": 5, "y": 5, "w": 12, "h": 12, "type": "Added", "label": "PDF <b>link</b>"}],
                },
                {
                    "id": "suppressed",
                    "title": "/quiet",
                    "before": "before.png",
                    "after": "after.png",
                    "boxes": [],
                },
                {
                    "id": "fallback",
                    "title": "/interlaced",
                    "before": "interlaced.png",
                    "after": "missing.png",
                },
            ],
            "physical_env": "Chrome 131 + iPhone 15 Safari",
            "physical_tests": [
                {"step": "Tap PDF <script>bad()</script>", "result": "PASS", "evidence": "View 2"}
            ],
            "measured": ["Unit + Playwright green"],
            "inferred": ["O(1) helper"],
            "not_verified": ["Android WebView"],
            "shortcuts": ["Client UTC clock"],
            "scorecard": {
                "dimensions": [{"name": "1. Correct", "score": 2, "note": "Covered"}],
                "score": "16/16",
                "lean": "-0 lines possible",
                "verdict": "MERGE",
                "fix_list": [],
            },
            "encoding": [
                {"defect": "Visual shift", "level": "test-gate", "rule": "e2e/billing.spec.ts", "status": "encoded"}
            ],
        }
        ev_path = ev_dir / "evidence.json"
        ev_path.write_text(json.dumps(evidence), encoding="utf-8")
        out_html = ev_dir / "custom.html"
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPT_DIR / "gates.py"),
                "report",
                "--repo",
                str(self.repo),
                "--check",
                "echo check-ok",
                "--verify",
                "echo verify-ok",
                "--evidence",
                str(ev_path),
                "--out",
                str(out_html),
                "--json",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["gate"], "GREEN")
        md_path = Path(payload["report_path"])
        html_path = Path(payload["html_report_path"])
        self.assertEqual(md_path, ev_dir / "custom.md")
        self.assertEqual(html_path, out_html)
        self.assertEqual(len(payload["views"][0]["boxes"]), 1)
        self.assertNotEqual(payload["views"][0]["id"], payload["views"][1]["id"])
        self.assertEqual(payload["views"][1]["boxes"][0]["type"], "Added")
        self.assertEqual(payload["views"][2]["boxes"], [])
        self.assertIn("file not found", payload["views"][3]["after"]["error"])
        self.assertNotIn("bytes", payload["views"][0]["before"])

        html_text = html_path.read_text(encoding="utf-8")
        self.assertIn("data:image/png;base64,", html_text)
        self.assertIn('class="diff-rect"', html_text)
        self.assertIn("echo check-ok", html_text)
        self.assertIn("echo verify-ok", html_text)
        self.assertIn("Chrome 131 + iPhone 15 Safari", html_text)
        self.assertIn("VERDICT: MERGE", html_text)
        self.assertNotIn("<script>alert(1)</script>", html_text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_text)
        self.assertNotIn("<img src=x", html_text)
        self.assertNotIn("<script>bad()</script>", html_text)
        self.assertNotIn("PDF <b>link</b>", html_text)

        md_text = md_path.read_text(encoding="utf-8")
        self.assertIn("### Visual UI diff views", md_text)
        self.assertIn("### Physical / manual test run", md_text)
        self.assertIn("VERDICT: MERGE", md_text)
        self.assertIn("e2e/billing.spec.ts", md_text)


if __name__ == "__main__":
    unittest.main()
