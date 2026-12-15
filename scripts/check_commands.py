"""Check the development CLI on public calibration prompts, without executing its output."""
from pathlib import Path
import shlex
import subprocess
import sys

CLI = Path(__file__).resolve().parents[1] / "build" / "askterm"
CASES = (
    ("What is listening on port 3000?", "lsof -nP -sTCP:LISTEN -iTCP:3000"),
    ("Какой процесс слушает порт 8080?", "lsof -nP -sTCP:LISTEN -iTCP:8080"),
    ("List all .log files recursively under the current directory",
     "/usr/bin/find -P . -type f -name '*.log' -print0"),
    ("Покажи список изменённых файлов в последнем коммите", "git show --name-only --format= HEAD"),
    ("Show all Git remote URLs", "git remote -v"),
    ("Show the macOS version", "sw_vers -productVersion"),
    ("покажи версию python3", "python3 --version"),
    ("Print the current username", "whoami"),
    ("Покажи имя последнего автора коммита Git", "git log -1 --format=%an"),
    ("Show the total size of the current directory in human-readable units", "du -sh ."),
    ("Count lines in README.md", "/usr/bin/wc -l ./README.md"),
)


def main():
    matched = 0
    for query, expected in CASES:
        result = subprocess.run([CLI, "--preview", query], stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=120)
        actual = result.stdout.strip()
        ok = (result.returncode == 0 and actual.startswith("$ ")
              and shlex.split(actual[2:]) == shlex.split(expected))
        matched += ok
        if not ok:
            print(f"Mismatch for {query!r}, expected {expected!r}, got {actual!r} {result.stderr!r}")
    print(f"{matched}/{len(CASES)} exact command matches")
    return int(matched != len(CASES))


if __name__ == "__main__":
    sys.exit(main())
