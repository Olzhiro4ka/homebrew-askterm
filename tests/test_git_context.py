from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tests import isolated_git

import git_context


class GitContext(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        self.enterContext(isolated_git())
        self.enterContext(patch.dict(os.environ, ASKTERM_MODEL="/missing/model"))
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.org")
        self.git("config", "core.hooksPath", os.devnull)

    def git(self, *args):
        return subprocess.check_output(["/usr/bin/git", *args])

    def commit(self, **files):
        for name, value in files.items():
            Path(name).write_text(value)
        self.git("add", ".")
        self.git("commit", "-qm", "Fixture")

    def report(self, json_output=True, code=0):
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(git_context.context(json_output), code)
        if not json_output:
            return out.getvalue()
        data = json.loads(out.getvalue())
        self.assertEqual(data["version"], 1)
        return data

    def test_mixed_index_is_read_only(self):
        old, new = "old\tname", "new\nname"
        self.commit(sample="base\n", **{old: "renamed\n"})
        Path("sample").write_text("staged\n")
        self.git("add", "sample")
        self.git("mv", old, new)
        Path("sample").write_text("unstaged\n")
        Path("имя файла").touch()
        index = Path(".git/index")
        before = index.stat().st_mtime_ns, index.read_bytes()
        data = self.report()
        self.assertEqual(data["branch"], "main")
        self.assertIsNone(data["upstream"])
        self.assertIsNone(data["ahead"])
        self.assertIsNone(data["behind"])
        sample = {"path": "sample", "status": "M"}
        self.assertCountEqual(data["staged"], [sample, {"previous_path": old, "path": new, "status": "R"}])
        self.assertEqual(data["unstaged"], [sample])
        self.assertEqual(data["untracked"], [{"path": "имя файла", "status": "?"}])
        self.assertEqual(data["conflicts"], [])
        output = self.report(False)
        self.assertIn("имя файла", output)
        self.assertIn(r"old\tname", output)
        self.assertIn(r"new\nname", output)
        self.assertEqual(before, (index.stat().st_mtime_ns, index.read_bytes()))

    def test_initial_detached_and_outside(self):
        self.assertIsNone(self.report()["head"])
        self.assertIn("No commits", self.report(False))
        self.commit(x="base")
        self.git("switch", "-q", "--detach")
        data = self.report()
        self.assertIsNone(data["branch"])
        self.assertEqual(data["head"], self.git("rev-parse", "HEAD").decode().strip())
        self.assertIn("Detached HEAD", self.report(False))
        os.chdir("..")
        self.assertIn("error", self.report(code=1))

    def test_local_tracking_and_conflict(self):
        self.commit(x="base")
        self.git("switch", "-qc", "other")
        self.commit(x="other")
        self.git("switch", "-q", "main")
        self.commit(x="main")
        self.git("branch", "--set-upstream-to=other")
        data = self.report()
        self.assertEqual((data["upstream"], data["ahead"], data["behind"]), ("other", 1, 1))
        with self.assertRaises(subprocess.CalledProcessError):
            self.git("merge", "other")
        conflict = self.report()
        self.assertEqual(conflict["conflicts"], [{"path": "x", "status": "UU"}])
        self.assertEqual(conflict["staged"] + conflict["unstaged"], [])
        with self.assertRaisesRegex(ValueError, "conflict"):
            git_context.staged_prompt()

    def test_empty_and_unstaged(self):
        self.commit(x="base")
        Path("x").write_text("unstaged")
        with self.assertRaisesRegex(ValueError, "No staged changes"):
            git_context.staged_prompt()

    def test_staged_prompt_shares_budget_and_excludes_unstaged_content(self):
        self.commit(z="base\n", **{"old name": "keep\n"})
        self.git("mv", "old name", "new\tname")
        Path("a").write_text("first\n" + "я" * 9000)
        Path("b\x1b[2J").write_bytes(b"\0private")
        Path("z").write_text("last\n")
        self.git("add", ".")
        Path("z").write_text("PRIVATE\n")
        with redirect_stderr(StringIO()) as err:
            prompt = git_context.staged_prompt()
        for expected in ["first", "last", "old name", r"new\tname", "binary"]:
            self.assertIn(expected, prompt)
        self.assertNotIn("private", prompt.lower())
        self.assertNotIn("\x1b", err.getvalue())
        self.assertIn("binary", err.getvalue())
        self.assertIn("truncated", err.getvalue())
        self.assertLessEqual(len(prompt.encode()), 4000)

    def test_many_files_have_complete_terminal_summary(self):
        for i in range(130):
            Path(f"file-{i:03}-with-a-long-name").write_text(f"payload-{i}\n")
        self.git("add", ".")
        with redirect_stderr(StringIO()) as err:
            prompt = git_context.staged_prompt()
        self.assertIn("file-129-with-a-long-name", err.getvalue())
        self.assertIn("omitted", err.getvalue())
        self.assertLessEqual(len(prompt.encode()), 4000)
