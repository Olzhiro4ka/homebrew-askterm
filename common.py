"""Shared validation and terminal formatting for built-in commands."""
import subprocess
import unicodedata

GIT = "/usr/bin/git"


def confirm_run(prompt: str, yolo: bool) -> bool:
    if yolo:
        return True
    answer = input(f"{prompt}? [Enter to run, n to cancel] ")
    return answer == "" or answer.strip().casefold() in ("y", "yes", "д", "да")


def safe(s, *, tabs=False):
    allowed = "\n\t" if tabs else "\n"
    return "".join(c if c in allowed or unicodedata.category(c)[0] != "C"
                   else f"\\u{ord(c):04x}" for c in s)


def field(s):
    if not s.strip() or s.splitlines() != [s] or safe(s) != s:
        raise ValueError("Expected a single printable line")
    return s


def git(*args):
    return subprocess.run([GIT, "--no-pager", *args], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, check=True).stdout


def branch(name, create):
    field(name)
    if name.startswith("-") or name in ("HEAD", "@"):
        raise ValueError("Expected a literal branch name")
    git("check-ref-format", "refs/heads/" + name)
    return ["git", "switch", *(["-c"] if create else ["--no-guess"]), name]
