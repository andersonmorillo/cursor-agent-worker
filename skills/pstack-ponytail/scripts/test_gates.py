import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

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
        self.assertIn("## 1. Garden and shape signals", content)
        self.assertIn("## 2. Deterministic validation gates", content)
        self.assertIn("## 3. Verification evidence", content)
        self.assertIn("## 4. Review scorecard", content)
        self.assertIn("SCORE: <sum>/16", content)
        self.assertIn("## 5. Defect-to-check encoding", content)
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


if __name__ == "__main__":
    unittest.main()
