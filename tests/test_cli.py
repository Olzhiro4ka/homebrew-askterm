import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests import isolated_git

import askterm
import engine
import setup_model


class Plans(unittest.TestCase):
    def test_brand(self):
        result = subprocess.run([sys.executable, str(Path(askterm.__file__)), "--version"],
                                check=True, capture_output=True, text=True)
        self.assertEqual(result.stdout.strip(), f"askterm {askterm.VERSION}")

    def test_russian(self):
        self.assertEqual(askterm.plan(["покажи текущую ветку"]), ["git", "branch", "--show-current"])
        self.assertEqual(askterm.plan(["создай ветку feat/shell"]), ["git", "switch", "-c", "feat/shell"])
        self.assertEqual(askterm.plan(["switch to main"]), ["git", "switch", "--no-guess", "main"])
        self.assertEqual(askterm.plan(["switch", "main"]), ["git", "switch", "--no-guess", "main"])

    def test_arguments(self):
        for arg in ("--force", "HEAD", "foo..bar", "a\nb", "a b", "\x1b[0m", "a\u202eb"):
            with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                askterm.plan(["switch", arg])
        self.assertEqual(askterm.plan(["commit", "fix $(echo hi)"])[-1], "fix $(echo hi)")
        self.assertNotIn("\x1b", askterm.safe("text\x1b[2J"))
        self.assertNotIn("\r", askterm.safe("x\ry"))

    def test_commit_subject_is_always_a_single_argument(self):
        for example in ('git commit -m "Fix math addition"', "`git commit --message 'Fix math addition'`",
                        'Fix math addition', '```sh\ngit commit -m "Fix math addition"\n```'):
            self.assertEqual(askterm.commit_subject(example), "Fix math addition")
        for example in ('git commit -am "Oops"', 'git commit -m "Oops" && echo extra',
                        'git commit -m ""', 'git commit -m "Oops"\nwhoami'):
            with self.assertRaises(ValueError):
                askterm.commit_subject(example)
        with (patch("git_context.staged_prompt", return_value="fixture"),
              patch("askterm.complete", return_value='git commit -m "Fix $(touch marker)"'),
              patch("askterm.confirm", return_value=0) as preview):
            self.assertEqual(askterm.main(["suggest-commit"]), 0)
            preview.assert_called_once_with(["git", "commit", "-m", "Fix $(touch marker)"], False)

    def test_execution_is_explicit(self):
        with patch("subprocess.run") as run:
            self.assertEqual(askterm.main(["--preview", "status"]), 0)
            with self.assertRaises(ValueError):
                askterm.main(["--run", "arbitrary command"])
            with patch("sys.stdin.isatty", return_value=False), self.assertRaises(ValueError):
                askterm.main(["--run", "status"])
            with patch("sys.stdin.isatty", return_value=True), patch("sys.stdout.isatty", return_value=True):
                with patch("builtins.input", return_value="n"):
                    self.assertEqual(askterm.main(["--run", "status"]), 1)
            run.assert_not_called()

    def test_git_in_temporary_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.getcwd()
            try:
                os.chdir(tmp)
                self.enterContext(isolated_git())
                subprocess.run(["git", "init", "-q", "-b", "main"], check=True)
                for key, value in [("user.email", "test@example.org"), ("user.name", "Test"),
                                   ("commit.gpgsign", "false"), ("core.hooksPath", "/dev/null")]:
                    subprocess.run(["git", "config", key, value], check=True)
                Path("sample").write_text("data")
                subprocess.run(["git", "add", "sample"], check=True)
                with patch("sys.stdin.isatty", return_value=True), patch("sys.stdout.isatty", return_value=True), patch("builtins.input", return_value="y"):
                    self.assertEqual(askterm.main(["--run", "commit", "init $(touch marker)"]), 0)
                    self.assertFalse(Path("marker").exists())
                    self.assertEqual(askterm.main(["--run", "new", "feat/test"]), 0)
                    self.assertEqual(askterm.git("branch", "--show-current").strip(), b"feat/test")
                    self.assertEqual(askterm.main(["--run", "switch", "main"]), 0)
            finally:
                os.chdir(old)

    def test_model_preview_never_runs_commands(self):
        with patch("engine.generate", return_value=["touch marker"]), patch("subprocess.run") as run:
            self.assertEqual(askterm.main(["--preview", "create a marker"]), 0)
            run.assert_not_called()
        for bad in ["echo ok\nwhoami", "ls\rhidden", "\x1b[2J", ""]:
            with self.assertRaises(ValueError):
                askterm.one_line(bad)

    def test_corrupt_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_bytes(b"bad")
            with self.assertRaises(ValueError):
                setup_model.fetch(path.parent, path.name, 3, "0" * 64)
            self.assertFalse(path.exists())

    def test_bpe(self):
        tok = engine.Tokenizer.__new__(engine.Tokenizer)
        tok.ids = list(range(256))
        tok.merge = lambda a, b: {(97, 98): (1, 257), (98, 99): (0, 256),
                                  (97, 256): (2, 258)}.get((a, b))
        self.assertEqual(tok.encode("abc abc"), [258, 32, 258])
        self.assertEqual(tok.encode("Я😀"), list("Я😀".encode()))

    def test_context_limit(self):
        tok = engine.Tokenizer.__new__(engine.Tokenizer)
        tok.context = 15
        tok.encode = lambda text: [1, 2]
        self.assertEqual(len(tok.prompt([("user", "ok")], 2)), 14)
        with self.assertRaises(ValueError):
            tok.prompt([("user", "ok")], 3)


class CommandModes(unittest.TestCase):
    def setUp(self):
        import io
        self.out = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.err = self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.tty = self.enterContext(patch("sys.stdin.isatty", return_value=True))
        self.enterContext(patch("sys.stdout.isatty", return_value=True))
        self.prompt = self.enterContext(patch("builtins.input", return_value=""))

    def test_enter_and_noninteractive_preview(self):
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, b"", b"")) as run:
            self.assertEqual(askterm.main(["покажи текущую ветку"]), 0)
            self.assertEqual(run.call_args.args[0], ["/usr/bin/git", "branch", "--show-current"])
            self.assertIn("$ git branch --show-current", self.out.getvalue())
            self.assertIn("Enter", self.prompt.call_args.args[0])
            self.tty.return_value = False
            self.assertEqual(askterm.main(["status"]), 0)
            self.assertEqual(run.call_count, 1)
            for flag in ("-y", "--yolo", "--yes"):
                self.assertEqual(askterm.main([flag, "status"]), 0)
            self.assertEqual(run.call_count, 4)
            self.prompt.assert_called_once()

    def test_command_output_preserves_tabs_only_in_output(self):
        result = subprocess.CompletedProcess([], 0, b"+\tline\n", b"a\tb\x1b[0m\n")
        with patch("subprocess.run", return_value=result):
            self.assertEqual(askterm.main(["diff"]), 0)
        self.assertIn("+\tline\n", self.out.getvalue())
        self.assertEqual(self.err.getvalue(), "a\tb\\u001b[0m\n")
        with self.assertRaises(ValueError):
            askterm.field("a\tb")

    def test_port_requests(self):
        for query in ("port 8080", "Какой процесс слушает порт 8080?", "What is listening on port 8080?"):
            self.assertEqual(askterm.plan([query]), ["lsof", "-nP", "-sTCP:LISTEN", "-iTCP:8080"])
        for bad in ("port 0", "port 65536", "port"):
            with self.assertRaises(ValueError):
                askterm.plan([bad])

    def test_examples_are_specific_to_the_requested_command(self):
        for request, expected in (
                ("покажи версию python3", "python3 --version"),
                ("Show the macOS version", "sw_vers -productVersion"),
                ("Покажи имя последнего автора коммита Git", "git log -1 --format=%an"),
                ("Покажи список изменённых файлов в последнем коммите", "git show --name-only"),
                ("List .log files recursively", "find . -type f"),
                ("Print the current username", "whoami"),
                ("Show the size of this folder", "du -sh"),
                ("Show Git remotes", "git remote -v")):
            prompt = askterm.command_prompt(request)
            self.assertIn(expected, prompt)
            self.assertNotIn("lsof", prompt)
        self.assertEqual(askterm.command_prompt("report disk usage"), askterm.SHELL)

    def test_model_command_with_confirmation(self):
        with patch("askterm.complete", return_value="printf 'hello world' | tr a-z A-Z"):
            self.assertEqual(askterm.main(["greet"]), 0)
            self.assertIn("$ printf 'hello world' | tr a-z A-Z", self.out.getvalue())
            self.assertTrue(self.out.getvalue().endswith("HELLO WORLD"))
            self.prompt.assert_called_once()
            self.prompt.return_value = "нет"
            with patch("subprocess.Popen") as run:
                self.assertEqual(askterm.main(["greet"]), 1)
                self.tty.return_value = False
                self.assertEqual(askterm.main(["greet"]), 0)
                run.assert_not_called()

    def test_yolo_model_uses_literal_arguments_and_propagates_errors(self):
        self.tty.return_value = False
        with patch("askterm.complete", return_value="printf '%s' 'a|b $(echo hi)'"):
            self.assertEqual(askterm.main(["--yolo", "greet"]), 0)
            self.assertTrue(self.out.getvalue().endswith("a|b $(echo hi)"))
        with patch("askterm.complete", return_value="false | cat"):
            self.assertEqual(askterm.main(["greet", "-y"]), 1)
        self.prompt.assert_not_called()

    def test_repair_once_and_reject_invalid_commands_before_start(self):
        with patch("askterm.complete", side_effect=["nonexistent_askterm_cmd", "echo repaired"]) as llm:
            self.assertEqual(askterm.main(["-y", "greet"]), 0)
            self.assertEqual(llm.call_count, 2)
            self.assertIn("unavailable", llm.call_args.args[0])
            self.assertTrue(self.out.getvalue().endswith("repaired\n"))
        for bad in ("sh -c 'echo bad'", "echo x | nonexistent_askterm_cmd", "whoami; echo hi",
                    'ls -R | grep -v ".*" | wc -l', "git commit -am oops", "echo > file",
                    "git commit -m subject | cat", "echo data | /usr/bin/git commit -m subject",
                    "echo hello && date", "echo $(date)", "find . -printf %s", "echo hi || echo"):
            with (self.subTest(bad=bad), patch("askterm.complete", return_value=bad),
                  patch("subprocess.Popen") as run):
                with self.assertRaisesRegex(ValueError, "Cannot prepare"):
                    askterm.main(["--yolo", "greet"])
                run.assert_not_called()
        self.prompt.assert_not_called()
