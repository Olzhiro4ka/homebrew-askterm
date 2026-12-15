import contextlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tests import isolated_git

import askterm
import git_plan


class GitPlanTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.enterContext(contextlib.chdir(directory.name))
        self.enterContext(isolated_git())
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.org")
        self.git("config", "core.hooksPath", ".git/hooks")
        self.file = Path("файл с пробелами")
        self.file.write_text("base")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.file.write_text("staged")
        self.git("add", ".")
        self.file.write_text("unstaged")

    @staticmethod
    def git(*args):
        return subprocess.check_output(["/usr/bin/git", *args]).decode().rstrip()

    def hook(self, name, body):
        hook = Path(".git/hooks", name)
        hook.write_text("#!/bin/sh\n" + body + "\n")
        hook.chmod(0o755)

    def invoke(self, query="new feat/test and commit subject", answers=(), run=True, tty=True, yolo=False):
        out = io.StringIO()
        with (contextlib.redirect_stdout(out), contextlib.redirect_stderr(out),
              patch("sys.stdin.isatty", return_value=tty),
              patch("sys.stdout.isatty", return_value=tty),
              patch("builtins.input", side_effect=answers) as prompts):
            code = git_plan.handle_plan(query, run, yolo)
        self.output = out.getvalue()
        self.prompts = prompts.call_count
        return code

    def test_single_commit_rechecks_index(self):
        def change(_):
            self.git("add", ".")
            return "yes"

        with (contextlib.redirect_stdout(io.StringIO()),
              patch("sys.stdin.isatty", return_value=True),
              patch("sys.stdout.isatty", return_value=True),
              patch("builtins.input", side_effect=change),
              self.assertRaisesRegex(ValueError, "index changed")):
            askterm.main(["commit", "initial review", "--run"])
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "1")

    def test_cli_dispatches_plan_before_basic_branch_action(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(askterm.main(["new", "feat/new", "and", "commit", "test"]), 0)
        self.assertIn("git commit -m test", out.getvalue())
        self.assertEqual(self.git("branch", "--show-current"), "main")

    def test_preview_is_read_only_and_shows_both_steps(self):
        before = Path(".git/index").read_bytes()
        self.assertEqual(self.invoke("Создай ветку feat/search и закоммить подготовленные изменения",
                                     run=False), 0)
        for detail in ("git switch -c feat/search", "git commit -m", str(self.file),
                       os.getcwd(), "main"):
            self.assertIn(detail, self.output)
        self.assertEqual(self.prompts, 0)
        self.assertEqual(before, Path(".git/index").read_bytes())
        self.assertEqual(self.git("branch", "--show-current"), "main")

    def test_create_and_commit_only_staged_content(self):
        message = "Add feature $(touch marker)"
        query = f"создай ветку feat/test и закоммить подготовленные изменения с сообщением {message}"
        with patch("subprocess.run", wraps=subprocess.run) as commands:
            self.assertEqual(self.invoke(query, ["да", "yes"]), 0, self.output)
        writes = [list(call.args[0]) for call in commands.call_args_list
                  if call.args[0][1] in ("switch", "commit")]
        self.assertEqual(writes, [["/usr/bin/git", "switch", "-c", "feat/test"],
                                  ["/usr/bin/git", "commit", "-m", message]])
        self.assertEqual(self.git("show", f"HEAD:{self.file}"), "staged")
        self.assertEqual(self.git("log", "-1", "--format=%s"), message)
        self.assertEqual(self.file.read_text(), "unstaged")
        self.assertFalse(Path("marker").exists())

    def test_switch_to_different_tip_and_prompt_for_message(self):
        self.git("switch", "-qc", "feature")
        Path("other").write_text("content")
        self.git("add", "other")
        self.git("commit", "-qm", "on feature", "--", "other")
        self.git("switch", "-q", "main")
        self.assertEqual(self.invoke("switch to feature and commit staged changes",
                                     ["My subject", "y", "д"]), 0, self.output)
        self.assertIn("git switch --no-guess feature", self.output)
        self.assertIn("other", self.output)
        self.assertEqual(self.git("log", "-1", "--format=%s"), "My subject")
        self.assertEqual(self.git("branch", "--show-current"), "feature")

    def test_refusal_and_interrupts_before_switch(self):
        for answer in ["no", "invalid", EOFError(), KeyboardInterrupt()]:
            with self.subTest(answer=answer):
                self.assertNotEqual(self.invoke(answers=[answer]), 0)
                self.assertEqual(self.git("branch", "--show-current"), "main")
                self.assertEqual(self.git("branch", "--list", "feat/test"), "")
        self.assertNotEqual(self.invoke("new feat/test and commit", [""]), 0)
        self.assertEqual(self.git("branch", "--show-current"), "main")

    def test_interactive_cli_accepts_enter_for_each_step(self):
        with (contextlib.redirect_stdout(io.StringIO()),
              patch("sys.stdin.isatty", return_value=True),
              patch("sys.stdout.isatty", return_value=True),
              patch("builtins.input", side_effect=["", ""]) as prompts):
            self.assertEqual(askterm.main(["new", "feat/enter", "and", "commit", "test"]), 0)
        self.assertEqual(prompts.call_count, 2)
        self.assertEqual(self.git("branch", "--show-current"), "feat/enter")
        self.assertEqual(self.git("log", "-1", "--format=%s"), "test")

    def test_yolo_cli_executes_both_steps_without_tty(self):
        with (contextlib.redirect_stdout(io.StringIO()) as out,
              patch("sys.stdin.isatty", return_value=False),
              patch("builtins.input", side_effect=AssertionError("Unexpected prompt"))):
            self.assertEqual(askterm.main(["--yolo", "new feat/auto and commit publish"]), 0)
        self.assertNotIn("needs confirmation", out.getvalue())
        self.assertIn("git commit -m publish", out.getvalue())
        self.assertEqual(self.git("branch", "--show-current"), "feat/auto")
        self.assertEqual(self.git("show", f"HEAD:{self.file}"), "staged")
        self.assertEqual(self.file.read_text(), "unstaged")

    def test_yolo_rejects_missing_message_before_switch(self):
        for tty in (False, True):
            self.assertNotEqual(self.invoke("new feat/test and commit staged changes",
                                            yolo=True, tty=tty), 0)
            self.assertIn("explicit commit message", self.output)
            self.assertEqual(self.prompts, 0)
            self.assertEqual(self.git("branch", "--list", "feat/test"), "")

    def test_yolo_still_checks_existing_branch_and_changed_index(self):
        self.assertNotEqual(self.invoke("new main and commit subject", yolo=True, tty=False), 0)
        self.assertIn("exists", self.output)
        self.hook("post-checkout", "git add .")
        self.assertNotEqual(self.invoke(yolo=True, tty=False), 0)
        self.assertEqual(self.prompts, 0)
        self.assertIn("index changed", self.output)
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "1")

    def test_refuse_second_step_without_rollback(self):
        self.assertNotEqual(self.invoke(answers=["y", "n"]), 0)
        self.assertEqual(self.git("branch", "--show-current"), "feat/test")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.git("rev-parse", "main"))
        for detail in ("Completed", "Skipped", "feat/test", "git status", str(self.file)):
            self.assertIn(detail, self.output)

    def test_requires_tty_and_staged_changes(self):
        self.assertNotEqual(self.invoke(tty=False), 0)
        self.assertIn("interactive", self.output)
        self.git("restore", "--staged", ".")
        self.assertNotEqual(self.invoke(), 0)
        self.assertIn("No staged", self.output)
        self.assertEqual(self.prompts, 0)

    def test_existing_and_ambiguous_branch(self):
        self.git("branch", "feat/test")
        self.git("branch", "fix/test")
        self.assertNotEqual(self.invoke(), 0)
        self.assertIn("exists", self.output)
        self.assertNotEqual(self.invoke("switch test and commit subject"), 0)
        self.assertIn("feat/test", self.output)
        self.assertIn("fix/test", self.output)
        self.assertEqual(self.prompts, 0)

    def test_index_changed_after_preview_same_file(self):
        def change(_):
            self.git("add", ".")
            return "y"

        self.assertNotEqual(self.invoke(answers=change), 0)
        self.assertEqual(self.git("branch", "--show-current"), "main")
        self.assertIn("index", self.output)

    def test_working_directory_changed_during_confirmation(self):
        original = os.getcwd()
        Path("subdir").mkdir()

        def change(_):
            os.chdir("subdir")
            return "yes"

        with contextlib.chdir(original):
            self.assertNotEqual(self.invoke(answers=change), 0)
            self.assertIn("Working directory changed", self.output)
            self.assertEqual(self.git("branch", "--show-current"), "main")

    def test_switch_cannot_consume_reviewed_changes(self):
        self.git("switch", "-qc", "feature")
        self.file.write_text("staged")
        self.git("commit", "-qm", "feature")
        self.git("switch", "-q", "main")
        self.file.write_text("staged")
        self.git("add", ".")
        self.assertNotEqual(self.invoke("переключись на feature и закоммить изменения"), 0)
        self.assertNotEqual(self.invoke("переключись на feature и закоммить подготовленные изменения"), 0)
        self.assertIn("Target branch changes staged paths", self.output)
        self.assertEqual(self.prompts, 0)
        self.assertEqual(self.git("branch", "--show-current"), "main")

    def test_head_changed_before_commit(self):
        def change(_):
            if self.git("branch", "--show-current") == "feat/test":
                self.git("switch", "-q", "main")
            return "yes"

        self.assertNotEqual(self.invoke(answers=change), 0)
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "1")
        self.assertIn("HEAD", self.output)

    def test_target_moved_after_preview(self):
        self.git("branch", "feature")

        def change(_):
            self.git("branch", "-D", "feature")
            return "yes"

        self.assertNotEqual(self.invoke("switch feature and commit subject", change), 0)
        self.assertEqual(self.git("branch", "--show-current"), "main")
        self.assertIn("target", self.output)

    def test_post_checkout_hook_cannot_silently_stage_files(self):
        self.hook("post-checkout", "git add .")
        self.assertNotEqual(self.invoke(answers=["yes"]), 0)
        self.assertEqual(self.prompts, 1)
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "1")
        self.assertIn("index", self.output)

    def test_commit_hook_failure_leaves_branch_and_index(self):
        self.hook("pre-commit", r"printf '\033[31mrejected\n' >&2 && exit 1")
        self.assertNotEqual(self.invoke(answers=["yes", "yes"]), 0)
        self.assertIn("rejected", self.output)
        self.assertNotIn("\x1b", self.output)
        self.assertIn("Completed", self.output)
        self.assertIn("Failed", self.output)
        self.assertIn("git status", self.output)
        self.assertEqual(self.git("branch", "--show-current"), "feat/test")
        self.assertEqual(self.git("show", f":{self.file}"), "staged")

    def test_unrelated_or_invalid_plans(self):
        for query in ("switch main", "commit something", "status", "ask new foo and commit"):
            self.assertIsNone(self.invoke(query))
        for name in ("--force", "HEAD", "foo..bar", "name\x1b", "@{-1}", "a\nb"):
            self.assertNotIn(self.invoke(f"new {name} and commit subject"), [None, 0])
        self.assertEqual(self.git("branch", "--show-current"), "main")
