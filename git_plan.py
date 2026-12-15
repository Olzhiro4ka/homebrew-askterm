"""Preview and confirm a local branch change followed by a staged commit."""
from dataclasses import dataclass, replace
import os
import re
import shlex
import subprocess
import sys

from common import GIT, branch, confirm_run, field, git, safe


@dataclass(frozen=True)
class State:
    cwd: str
    repository: bytes
    ref: bytes
    head: bytes
    target: bytes
    staged: tuple[tuple[bytes, bytes], ...]


@dataclass(frozen=True)
class Plan:
    switch: tuple[str, ...]
    commit: tuple[str, ...]
    before: State
    after_switch: State
    changed_paths: tuple[bytes, ...]


def _parse(query):
    match = re.fullmatch(
        r"(new|create branch|switch(?: to)?|создай ветку|переключись на(?: ветку)?) "
        r"([^ ]+) (and commit|и закоммить)(?: (.+))?", query, re.I | re.S)
    if not match:
        return None
    field(query)
    action, name, verb, rest = match.groups()
    action = action.casefold()
    create = action in ("new", "create branch", "создай ветку")
    if rest:
        description = (r"(?:подготовленные изменения(?: |$))?(?:с сообщением (.+))?"
                       if verb.casefold() == "и закоммить" else
                       r"(?:staged changes(?: |$))?(?:with message (.+))?")
        suffix = re.fullmatch(description, rest, re.I)
        if suffix:
            rest = suffix[1]
        elif action not in ("new", "switch") or rest.casefold().startswith("staged changes"):
            raise ValueError("Use 'new NAME and commit MESSAGE' or 'switch NAME and commit MESSAGE'")
    return name, create, rest


def _optional(*args):
    try:
        return git(*args).removesuffix(b"\n")
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 1:
            raise
        return b""


def _snapshot(name):
    # Raw records pin both blob IDs and modes, even when only the contents of
    # an already staged file change. Ignore unstaged edits and index stat data.
    repository = git("rev-parse", "--absolute-git-dir", "--show-toplevel",
                     "--path-format=absolute", "--git-path", "index")
    ref = _optional("symbolic-ref", "-q", "HEAD")
    head = _optional("rev-parse", "--verify", "--quiet", "HEAD")
    target = _optional("rev-parse", "--verify", "--quiet", "refs/heads/" + name) if name else b""
    records = git("diff", "--cached", "--raw", "--no-color", "--no-abbrev", "--no-renames",
                  "--ignore-submodules=none", "--no-relative", "--no-ext-diff",
                  "--no-textconv", "-z", "--").split(b"\0")[:-1]
    staged = tuple(zip(records[::2], records[1::2], strict=True))
    return State(os.getcwd(), repository, ref, head, target, staged)


def _prepare(name, create, message, run):
    switch = branch(name, create)
    state = _snapshot(name)
    if create and state.target:
        raise ValueError(f"Branch {name!r} already exists. Use switch to select it.")
    if not create and not state.target:
        refs = git("for-each-ref", "--format=%(refname:strip=2)", "refs/heads").splitlines()
        choices = [os.fsdecode(ref) for ref in refs if ref.endswith(b"/" + os.fsencode(name))]
        hint = " Choose an exact name from " + shlex.join(choices) if choices else ""
        raise ValueError(f"No local branch {name!r}.{hint}")
    if not state.staged:
        raise ValueError("No staged changes. Review git status before planning a commit.")
    if any(record.endswith(b" U") for record, _ in state.staged):
        raise ValueError("Resolve staged conflicts before switching branches.")

    changed_paths = ()
    if not create and state.head != state.target:
        if not state.head:
            raise ValueError("Review the unborn branch before switching to a different tip.")
        changed_paths = tuple(git("diff", "--no-ext-diff", "--no-textconv", "--no-relative",
                                  "--ignore-submodules=none", "--name-only", "--no-renames", "-z",
                                  state.head.decode(), state.target.decode(), "--").split(b"\0")[:-1])
        if set(changed_paths).intersection(path for _, path in state.staged):
            raise ValueError("Target branch changes staged paths. Review git status before switching.")
    if not message and run:
        message = input("Commit message (empty cancels): ")
        if not message.strip():
            raise ValueError("Cancelled")
    commit = ("git", "commit", "-m", field(message) if message else "<message>")
    tip = state.head if create else state.target
    after = replace(state, ref=os.fsencode("refs/heads/" + name), head=tip, target=tip)
    return Plan(tuple(switch), commit, state, after, changed_paths)


def _location(state):
    ref = os.fsdecode(state.ref.removeprefix(b"refs/heads/")) or "detached"
    return safe(f"{ref} {state.head[:12].decode() or '(unborn)'}")


def _show_index(state):
    print("Staged files (status and new blob ID)")
    for record, path in state.staged:
        _, _, _, new, status = record.split()
        print(f"  {status.decode()} {new[:12].decode()} {os.fsdecode(path)!r}")
    if not state.staged:
        print("  (none)")


def review_index():
    state = _snapshot(None)
    _show_index(state)
    if not state.staged:
        raise ValueError("No staged changes")
    if any(record.endswith(b" U") for record, _ in state.staged):
        raise ValueError("Resolve conflicts before committing.")
    return state


def verify_index(expected):
    try:
        _validate(None, expected)
    except ValueError:
        _show_index(_snapshot(None))
        raise


def _preview(plan, yolo):
    print(f"Current HEAD {_location(plan.before)}")
    effect = "Create and switch to a new branch" if "-c" in plan.switch else "Switch to a local branch"
    print(f"1. {effect} if the destination and HEAD are unchanged.")
    print(f"   In {plan.before.cwd!r}\n   $ {shlex.join(plan.switch)}")
    for path in plan.changed_paths:
        print(f"   Branch differs at {os.fsdecode(path)!r}")
    print(f"2. Commit only the reviewed index on {_location(plan.after_switch)} if unchanged.")
    print(f"   In {plan.after_switch.cwd!r}\n   $ {shlex.join(plan.commit)}")
    _show_index(plan.before)
    if not yolo:
        print("Each step needs confirmation.")
    print("The branch stays switched if the commit fails.", flush=True)


def _validate(name, expected):
    if os.getcwd() != expected.cwd:
        raise ValueError(f"Working directory changed since preview at {expected.cwd!r}.")
    current = _snapshot(name)
    if current.repository != expected.repository:
        raise ValueError(f"Repository changed since preview at {expected.cwd!r}.")
    if (current.ref, current.head) != (expected.ref, expected.head):
        raise ValueError(f"Expected HEAD {_location(expected)}, found {_location(current)}.")
    if current.target != expected.target:
        raise ValueError(f"Branch target {name!r} changed since preview.")
    if current.staged != expected.staged:
        raise ValueError("The index changed since preview. Compare the staged files below.")


def _execute(plan, yolo):
    name = plan.switch[-1]
    completed = []
    steps = ("switch", "commit")
    failed = None
    try:
        for label, args, expected in zip(steps, (plan.switch, plan.commit),
                                         (plan.before, plan.after_switch)):
            if label == "commit":
                _validate(name, expected)
                _show_index(expected)
            if not confirm_run(f"Run {shlex.join(args)}", yolo):
                raise ValueError("Cancelled")
            _validate(name, expected)
            failed = label
            result = subprocess.run([GIT, *args[1:]], capture_output=True)
            for data, stream in ((result.stdout, sys.stdout), (result.stderr, sys.stderr)):
                if data:
                    print(safe(data.decode(errors="replace").rstrip()), file=stream)
            if result.returncode:
                return result.returncode
            completed.append(label)
            failed = None
        return 0
    finally:
        if len(completed) < len(steps):
            print("Completed", ", ".join(completed) or "(none)")
            if failed:
                print("Failed", failed)
            skipped = steps[len(completed) + int(bool(failed)):]
            print("Skipped", ", ".join(skipped) or "(none)")
            if os.getcwd() == plan.before.cwd:
                try:
                    state = _snapshot(name)
                    print(f"Current HEAD {_location(state)} in {state.cwd!r}")
                    _show_index(state)
                except (OSError, subprocess.CalledProcessError):
                    print("Could not read the current repository.")
            print("Review git status and git diff --cached before retrying.")


def handle_plan(query: str, run: bool, yolo: bool = False) -> int | None:
    """Return None for requests outside the branch-and-commit grammar."""
    try:
        request = _parse(query)
        if request is None:
            return None
        if yolo and not request[2]:
            raise ValueError("--yolo requires an explicit commit message")
        if run and not yolo and not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise ValueError("--run requires an interactive terminal")
        plan = _prepare(*request, run)
        _preview(plan, yolo)
        return _execute(plan, yolo) if run else 0
    except (EOFError, KeyboardInterrupt):
        print("Cancelled", file=sys.stderr)
        return 130
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode(errors="replace").strip() if exc.stderr else "Git command failed"
        print(safe(detail), file=sys.stderr)
        return exc.returncode
    except (ValueError, OSError) as exc:
        print(safe(str(exc)), file=sys.stderr)
        return 1
