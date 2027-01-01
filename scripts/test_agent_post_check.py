"""The hook that asks agents to say who they are (AGENTS.md)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from agent_post_check import refusal

ROOT = Path(__file__).resolve().parent.parent
LINE = "Agent: Claude Code / some-model"


def run(event):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "agent_post_check.py")],
        input=json.dumps(event),
        capture_output=True,
        text=True,
    )


class AgentPostCheckTests(unittest.TestCase):
    def test_a_post_without_the_line_is_refused(self):
        for command in (
            "gh issue comment 3 --body 'no line'",
            "gh issue create --title t --body 'text, then Agent: x / y'",
            "cd x && gh pr create --fill",
            "gh pr review 4 --approve",
            "gh pr edit 4 --body 'new'",
            "gh api repos/o/r/issues/3/comments -f body='no line'",
            "gh api -X PATCH repos/o/r/pulls/3 --input missing.json",
        ):
            with self.subTest(command=command):
                self.assertTrue(refusal(command))

    def test_other_commands_pass(self):
        for command in (
            f"gh issue comment 3 --body '{LINE}\n\ntext'",
            f"gh pr create --title t --body \"$(cat <<'EOF'\n{LINE}\nEOF\n)\"",
            f"gh api repos/o/r/issues/3/comments -f body='{LINE}'",
            "gh issue view 3",
            "gh pr edit 4 --add-label x",
            "gh api repos/o/r/issues/3/labels -f 'labels[]=agent:claude'",
            "gh api repos/o/r/issues/3",
            "git commit -m 'no line needed'",
        ):
            with self.subTest(command=command):
                self.assertIsNone(refusal(command))

    def test_a_body_file_is_read(self):
        for command in (
            "gh issue comment 3 --body-file b.md",
            "gh issue comment 3 -F b.md",
            "gh api repos/o/r/issues/3/comments -F body=@b.md",
        ):
            with self.subTest(command=command), tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                (tmp_path / "b.md").write_text("no line\n")
                self.assertTrue(refusal(command, tmp_path))
                (tmp_path / "b.md").write_text(f"<!-- header -->\n{LINE}\n")
                self.assertIsNone(refusal(command, tmp_path))

    def test_claude_and_codex_are_blocked_by_exit_2(self):
        r = run({"tool_name": "Bash", "tool_input": {"command": "gh issue comment 1 --body x"}, "cwd": str(ROOT)})
        self.assertEqual(r.returncode, 2)
        self.assertIn("AGENTS.md", r.stderr)
        self.assertEqual(run({"tool_name": "Bash", "tool_input": {"command": "ls"}}).returncode, 0)

    def test_antigravity_is_answered_on_stdout(self):
        def ask(c):
            return json.loads(run({"toolCall": {"name": "run_command", "args": {"CommandLine": c}}}).stdout)

        self.assertEqual(ask("gh issue comment 1 --body x")["decision"], "deny")
        self.assertEqual(ask("ls"), {})


if __name__ == "__main__":
    unittest.main()
