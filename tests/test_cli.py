import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import asmsh
import engine
import setup_model


class Plans(unittest.TestCase):
    def test_russian(self):
        self.assertEqual(asmsh.plan(["покажи текущую ветку"]), ["git", "branch", "--show-current"])
        self.assertEqual(asmsh.plan(["создай ветку feat/shell"]), ["git", "switch", "-c", "feat/shell"])
        self.assertEqual(asmsh.plan(["switch to main"]), ["git", "switch", "--no-guess", "main"])
        self.assertEqual(asmsh.plan(["switch", "main"]), ["git", "switch", "--no-guess", "main"])

    def test_arguments(self):
        for arg in ("--force", "HEAD", "foo..bar", "a\nb", "a b", "\x1b[0m", "a\u202eb"):
            with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                asmsh.plan(["switch", arg])
        self.assertEqual(asmsh.plan(["commit", "fix $(echo hi)"])[-1], "fix $(echo hi)")
        self.assertNotIn("\x1b", asmsh.safe("text\x1b[2J"))
        self.assertNotIn("\r", asmsh.safe("x\ry"))

    def test_execution_is_explicit(self):
        with patch("subprocess.run") as run:
            self.assertEqual(asmsh.main(["status"]), 0)
            with self.assertRaises(ValueError):
                asmsh.main(["--run", "arbitrary command"])
            with patch("sys.stdin.isatty", return_value=False), self.assertRaises(ValueError):
                asmsh.main(["--run", "status"])
            with patch("sys.stdin.isatty", return_value=True), patch("sys.stdout.isatty", return_value=True):
                with patch("builtins.input", return_value=""):
                    self.assertEqual(asmsh.main(["--run", "status"]), 1)
            run.assert_not_called()

    def test_git_in_temporary_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.getcwd()
            try:
                os.chdir(tmp)
                subprocess.run(["git", "init", "-q", "-b", "main"], check=True)
                for key, value in [("user.email", "test@example.org"), ("user.name", "Test"),
                                   ("commit.gpgsign", "false"), ("core.hooksPath", "/dev/null")]:
                    subprocess.run(["git", "config", key, value], check=True)
                Path("sample").write_text("data")
                subprocess.run(["git", "add", "sample"], check=True)
                with patch("sys.stdin.isatty", return_value=True), patch("sys.stdout.isatty", return_value=True), patch("builtins.input", return_value="y"):
                    self.assertEqual(asmsh.main(["--run", "commit", "init $(touch marker)"]), 0)
                    self.assertFalse(Path("marker").exists())
                    self.assertEqual(asmsh.main(["--run", "new", "feat/test"]), 0)
                    self.assertEqual(asmsh.git("branch", "--show-current").strip(), b"feat/test")
                    self.assertEqual(asmsh.main(["--run", "switch", "main"]), 0)
            finally:
                os.chdir(old)

    def test_model_never_runs_commands(self):
        with patch("engine.generate", return_value=["touch marker"]), patch("subprocess.run") as run:
            self.assertEqual(asmsh.main(["create a marker"]), 0)
            run.assert_not_called()
        for bad in ["echo ok\nwhoami", "ls\rhidden", "\x1b[2J", ""]:
            with self.assertRaises(ValueError):
                asmsh.one_line(bad)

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
