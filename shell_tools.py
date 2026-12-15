"""Offline file previews and bounded, read-only build log diagnostics."""

import heapq
import io
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile

from common import GIT, confirm_run, field, git, safe

FIND = "/usr/bin/find"
TAIL = "/usr/bin/tail"
WC = "/usr/bin/wc"
REPO_FILES = [GIT, "--no-pager", "--no-optional-locks", "ls-files", "--cached",
              "--others", "--exclude-standard", "--deduplicate", "--full-name", "-z", "--", ":/"]
LOG_LIMIT = 16384
DIAGNOSTICS = {
    "diagnose", "explain error", "explain the error", "why did the build fail",
    "explain why the build failed", "объясни ошибку", "почему упала сборка",
    "объясни, почему упала сборка", "объясни почему упала сборка",
}
# Only these literal checks can appear as suggestions. Never copy log arguments.
CHECKS = (
    (r"not a git repository|не является репозиторием git", ["pwd"]),
    (r"no upstream branch|has no upstream|нет вышестоящей ветки", ["git", "branch", "-vv"]),
    (r"pathspec .*did not match|invalid reference|unknown revision", ["git", "branch", "--all"]),
    (r"could not read from remote|repository .*not found", ["git", "remote"]),
    (r"nothing to commit|local changes .*overwritten|unmerged files|conflict \(|"
     r"нечего коммитить|конфликт \(", ["git", "status", "--short", "--branch"]),
    (r"no space left on device|нет места на устройстве", ["df", "-h", "."]),
    (r"permission denied|operation not permitted|отказано в доступе", ["ls", "-ld", "."]),
    (r"command not found|команда не найдена", ["printenv", "PATH"]),
    (r"modulenotfounderror|no module named", ["python3", "-m", "pip", "check"]),
    (r"invalid active developer path|unable to find utility", ["xcode-select", "-p"]),
    (r"no such file or directory|file not found|нет такого файла", ["pwd"]),
)


def _visible(text):
    return safe(text).replace("\n", "\\n").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def diagnose():
    if sys.stdin.isatty():
        raise ValueError("Pipe build or Git output into askterm diagnose")
    data = sys.stdin.read(LOG_LIMIT + 1)
    if len(data) > LOG_LIMIT:
        print(f"Input truncated to {LOG_LIMIT} characters", file=sys.stderr)
    lines = re.sub(r"\x1b\[[0-9;]*m", "", data[:LOG_LIMIT]).splitlines()
    for line in reversed(lines):
        for pattern, check in CHECKS:
            match = re.search(pattern, line, re.I)
            if match:
                start = max(0, match.start() - 120)
                print("Cause  " + _visible(line[start:start + 400]))
                print("Check  " + shlex.join(check))
                return 0
    print("No recognized error. Try piping a shorter excerpt or using askterm ask.")
    return 1


def _count(word):
    if not word:
        return 10
    words = {"five": 5, "пять": 5, "ten": 10, "десять": 10}
    if word.casefold() in words:
        return words[word.casefold()]
    if not re.fullmatch(r"[0-9]{1,4}", word) or not 1 <= int(word) <= 1000:
        raise ValueError("Use a count from 1 to 1000")
    return int(word)


def _path(value):
    # A relative path must never become a find expression or tail option.
    field(value)
    return value if value.startswith(("/", "./", "../")) or value == "." else "./" + value


def _directory(value, natural):
    if not value or natural and value.casefold().rstrip("?.") in {
        "here", "здесь", "тут", "in this folder", "in the current folder", "in this directory",
        "in the current directory", "в текущей папке", "в этом каталоге", "в текущем каталоге",
    }:
        return "."
    match = re.fullmatch(r"(?:in|в) (.+)", value, re.I)
    if not match:
        raise ValueError("Choose a directory with 'in DIR' or use 'here'")
    return _path(match[1])


def file_plan(query):
    """Return the program arguments and the optional number of sizes to show."""
    largest = re.fullmatch(
        r"(?:(?:list|show|find|what are|which are|найди|покажи|какие) )?(?:the )?"
        r"(?:(\d+|five|ten|пять|десять) )?"
        r"(?:largest files|biggest files|самых больших файлов|самые большие файлы)(?: (.+)|[?.])?",
        query, re.I)
    short = re.fullmatch(r"largest(?: (?!in )(\S+))?(?: (in .+))?", query, re.I)
    if largest or short:
        count, folder = (largest or short).groups()
        if largest and folder and re.fullmatch(
                r"(?:в (?:(?:этом|текущем) )?(?:репозитории|репо)|"
                r"in (?:(?:this|the|the current) )?repo(?:sitory)?)[?.]?", folder, re.I):
            return REPO_FILES, _count(count)
        directory = _directory(folder, natural=bool(largest))
        return [FIND, "-P", directory, "-type", "f", "-print0"], _count(count)

    lines = re.fullmatch(
        r"(?:count (?:the )?lines in|how many lines (?:are )?in|"
        r"посчитай (?:количество строк|строки) в|сколько строк в)(?: (?:file|файле))? (.+)", query, re.I)
    if lines:
        path = lines[1].removesuffix("?") if query.casefold().startswith(("сколько ", "how ")) else lines[1]
        return [WC, "-l", _path(path)], 0

    tail = re.fullmatch(
        r"(?:(?:show (?:the )?)?last|(?:покажи )?последние) (\w+) "
        r"(?:lines?|строк[иу]?) (?:of |from |из )?(.+)", query, re.I)
    if not tail:
        tail = re.fullmatch(r"tail(?: ([+-]?\d+|five|пять|ten|десять))? (.+)", query, re.I)
    if tail:
        if tail[1] is None and tail[2].isdigit():
            raise ValueError("Use tail [N] FILE")
        return [TAIL, "-n", str(_count(tail[1])), _path(tail[2])], 0

    extension = re.fullmatch(
        r"(?:(?:list|find|show) (?:all )?\.([a-z0-9._+-]+) files"
        r"(?: recursively)?(?: (?:under|in) (?:the current directory|this folder))?|"
        r"(?:покажи|найди) (?:все )?файлы (?:с расширением )?\.([a-z0-9._+-]+)"
        r"(?: рекурсивно)?(?: в текущей папке)?)", query, re.I)
    if extension:
        pattern = "*." + (extension[1] or extension[2])
        return [FIND, "-P", ".", "-type", "f", "-name", pattern, "-print0"], 0
    search = re.fullmatch(r"(find files|найди файлы|find) (\S+)(?: (.+))?", query, re.I)
    if search:
        prefix, pattern, folder = search.groups()
        if pattern.casefold() in {"files", "in", "в"} or "/" in pattern:
            raise ValueError("Use find PATTERN [in DIR] with a file name like '*.py'")
        directory = _directory(folder, natural=prefix.casefold() != "find")
        return [FIND, "-P", directory, "-type", "f", "-name", field(pattern), "-print0"], 0
    if re.match(r"(?:tail|find|largest|найди файлы)(?:\s|$)", query, re.I):
        raise ValueError("Use tail [N] FILE, find PATTERN [in DIR] or largest [N] [in DIR]")
    return None


def _paths(stream):
    pending = b""
    while chunk := stream.read(65536):
        paths = (pending + chunk).split(b"\0")
        pending = paths.pop()
        yield from map(os.fsdecode, paths)


def _sizes(paths, root=None):
    for path in paths:
        target = path
        if root is not None:
            target = os.path.join(root, path)
            # A tracked directory may have been replaced by a symlink.
            parent = os.path.dirname(target)
            if os.path.realpath(parent) != parent:
                continue
        try:
            info = os.stat(target, follow_symlinks=False)
        except (FileNotFoundError, NotADirectoryError):
            continue
        if stat.S_ISREG(info.st_mode):
            yield -info.st_size, path


def _run(args, limit):
    root = None
    if args == REPO_FILES:
        try:
            root = os.path.realpath(os.fsdecode(git("rev-parse", "--show-toplevel").removesuffix(b"\n")))
        except subprocess.CalledProcessError as exc:
            raise ValueError("Run this request inside a Git working tree") from exc
    if args[0] in (TAIL, WC) and not os.path.isfile(args[-1]):
        raise ValueError("Choose an existing regular file")
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as process:
        if args[0] in (TAIL, WC):
            with io.TextIOWrapper(process.stdout, encoding="utf-8", errors="replace",
                                  newline="\n") as output:
                while chunk := output.read(8192):
                    print(safe(chunk, tabs=True), end="")
        elif limit:
            for size, path in heapq.nsmallest(limit, _sizes(_paths(process.stdout), root)):
                print(f"{-size:12d}  {_visible(path)}")
        else:
            for path in _paths(process.stdout):
                print(_visible(path))
    if process.returncode:
        print("Could not read all paths. Check the path and permissions.", file=sys.stderr)
    return process.returncode


def handle_shell(query: str, run: bool, yolo=False) -> int | None:
    plan = file_plan(query)
    if plan is None:
        return None
    args, limit = plan
    print("$ " + shlex.join(args), flush=True)
    if args == REPO_FILES:
        print("Repository files include tracked and non-ignored new files, relative to the root.")
    if limit:
        print(f"AskTerm will show the {limit} largest files in bytes, largest first.")
    if not run:
        return 0
    if not yolo and not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise ValueError("--run requires an interactive terminal")
    if not confirm_run(f"{_visible(os.getcwd())}\nRun", yolo):
        print("Cancelled")
        return 1
    return _run(args, limit)


def _pipeline(line):
    """Split unquoted pipes only. Never reinterpret shell syntax as literal arguments."""
    start = 0
    quote = None
    escaped = False
    for i, char in enumerate(line):
        if escaped:
            escaped = False
        elif char == "\\" and quote != "'":
            escaped = True
        elif char == quote:
            quote = None
        elif char in "$`" and quote != "'":
            raise ValueError("Use literal arguments without shell expansion")
        elif not quote:
            if char in "\"'":
                quote = char
            elif char == "|":
                yield shlex.split(line[start:i])
                start = i + 1
            elif char in ";&<>()*?[]{}~#":
                raise ValueError("Use simple commands and quote literal patterns")
    yield shlex.split(line[start:])


def model_plan(line):
    """Validate all stages before launching the first program."""
    commands = list(_pipeline(field(line.removeprefix("$ "))))
    for args in commands:
        if not args or not args[0] or args[0].startswith("-"):
            raise ValueError("Expected a program at each pipeline stage")
        name = os.path.basename(args[0])
        if name in {"sh", "bash", "zsh", "ksh", "dash", "fish", "csh", "tcsh", "sudo"}:
            raise ValueError("Call the program directly without a shell or sudo")
        if not shutil.which(args[0]):
            raise ValueError(f"Program {args[0]!r} is unavailable on this Mac")
        if name == "git" and "commit" in args[1:]:
            if len(commands) != 1 or args[1:3] != ["commit", "-m"] or len(args) != 4:
                raise ValueError("Use git commit -m 'subject' alone for staged changes")
            args[0] = "git"
            field(args[-1])
        if name == "find" and "-printf" in args:
            raise ValueError("Use macOS find options")
        if name == "grep" and "-v" in args and ".*" in args and "-F" not in args:
            raise ValueError("grep -v '.*' discards every line")
    return commands


def run_model_plan(commands, run, yolo):
    print("$ " + " | ".join(map(shlex.join, commands)), flush=True)
    if not run:
        return 0
    if not confirm_run(f"{_visible(os.getcwd())}\nRun model command", yolo):
        print("Cancelled")
        return 1
    # Keep stderr separate from the pipeline without blocking writers on a full pipe.
    processes = []
    with tempfile.TemporaryFile() as errors:
        try:
            for args in commands:
                previous = processes[-1].stdout if processes else subprocess.DEVNULL
                process = subprocess.Popen(args, stdin=previous, stdout=subprocess.PIPE, stderr=errors)
                processes.append(process)
                if len(processes) > 1:
                    previous.close()
            with io.TextIOWrapper(process.stdout, encoding="utf-8", errors="replace", newline="\n") as out:
                while chunk := out.read(8192):
                    print(safe(chunk, tabs=True), end="")
            codes = [proc.wait() for proc in processes]
        finally:
            for proc in processes:
                proc.stdout.close()
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
        errors.seek(0)
        with io.TextIOWrapper(errors, encoding="utf-8", errors="replace", newline="\n") as err:
            while chunk := err.read(8192):
                print(safe(chunk, tabs=True), end="", file=sys.stderr)
    return next((code for code in reversed(codes) if code and code != -signal.SIGPIPE), codes[-1])
