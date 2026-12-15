"""Read local Git facts and prepare bounded, staged-only commit prompts."""
from itertools import chain
import json
import os
import subprocess
import sys

from common import GIT

READ_ONLY = (GIT, "--no-pager", "--no-optional-locks")
GROUPS = ("conflicts", "staged", "unstaged", "untracked")
PROMPT_BYTES = 4000


def _local_env():
    # A partial clone may otherwise fetch missing blobs for a status or diff.
    return dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")


def parse_status(raw):
    report = dict(version=1, branch=None, head=None, upstream=None, ahead=None, behind=None)
    report.update({group: [] for group in GROUPS})
    records = iter(os.fsdecode(raw).split("\0"))
    for record in records:
        if record.startswith("# "):
            key, _, value = record[2:].partition(" ")
            if key == "branch.oid" and value != "(initial)":
                report["head"] = value
            elif key == "branch.head" and value != "(detached)":
                report["branch"] = value
            elif key == "branch.upstream":
                report["upstream"] = value
            elif key == "branch.ab":
                ahead, behind = value.split()
                report.update(ahead=int(ahead), behind=-int(behind))
        elif record.startswith("? "):
            report["untracked"].append(dict(path=record[2:], status="?"))
        elif record.startswith("u "):
            fields = record.split(" ", 10)
            report["conflicts"].append(dict(path=fields[10], status=fields[1]))
        elif record.startswith(("1 ", "2 ")):
            rename = record[0] == "2"
            fields = record.split(" ", 9 if rename else 8)
            old = next(records) if rename else None
            for group, status in zip(("staged", "unstaged"), fields[1]):
                if status != ".":
                    item = dict(path=fields[-1], status=status)
                    if status in ("R", "C"):
                        item["previous_path"] = old
                    report[group].append(item)
    return report


def _paths(item):
    old = f"{item['previous_path']!r} -> " if "previous_path" in item else ""
    return old + repr(item["path"])


def format_context(report):
    if report["head"] is None:
        header = f"{report['branch']!r} (No commits yet)"
    elif report["branch"] is None:
        header = f"Detached HEAD at {report['head'][:12]}"
    else:
        header = f"Branch {report['branch']!r}"
    if report["upstream"] is not None:
        header += f" tracking {report['upstream']!r}"
        if report["ahead"] is not None:
            header += f" (ahead {report['ahead']}, behind {report['behind']})"
    elif report["branch"] is not None:
        header += " (no upstream)"
    lines = [header]
    for group in GROUPS:
        if report[group]:
            lines.append(f"{group.title()} ({len(report[group])})")
            lines.extend(f"  {entry['status']} {_paths(entry)}" for entry in report[group])
    if len(lines) == 1:
        lines.append("Working tree clean")
    return "\n".join(lines)


def context(json_output=False):
    result = subprocess.run([*READ_ONLY, "status", "--porcelain=v2", "--branch", "-z",
                             "--ahead-behind", "--renames", "--untracked-files=all"],
                            env=_local_env(), capture_output=True)
    if result.returncode:
        error = result.stderr.decode(errors="replace").strip() or "Git status failed"
        if json_output:
            print(json.dumps(dict(version=1, error=error)))
        else:
            print(f"askterm: {error!r}", file=sys.stderr)
        return 1
    report = parse_status(result.stdout)
    print(json.dumps(report) if json_output else format_context(report))
    return 0


def _staged_files(header):
    # Git writes --raw records first, then --numstat records in the same order.
    records = iter(os.fsdecode(header).split("\0"))
    files = []
    record = next(records)
    while record.startswith(":"):
        status = record.split()[-1][0]
        if status == "U":
            raise ValueError("Resolve Git conflicts before drafting a commit")
        item = dict(status=status, path=next(records))
        if status in ("R", "C"):
            item["previous_path"], item["path"] = item["path"], next(records)
        files.append(item)
        record = next(records)
    for number, item in enumerate(files, 1):
        if number > 1:
            record = next(records)
        added, removed, name = record.split("\t", 2)
        if not name:
            next(records)  # previous path
            name = next(records)
        if name != item["path"]:
            raise ValueError("Inconsistent staged file summary")
        stat = "binary" if added == "-" else f"+{added} -{removed}"
        label = f"[{number}] {item['status']} {_paths(item)} {stat}"
        print(label, file=sys.stderr)
        item.update(label=label, text=added != "-" and (added, removed) != ("0", "0"))
    return files


def _read_hunks(files, selected, lines):
    # A file changing type is represented by a deletion and an addition.
    order = iter(i for i, item in enumerate(files, 1)
                 for _ in range(2 if item["status"] == "T" else 1))
    fragment = None
    start = True
    in_hunk = False
    for line in lines:
        if start and line.startswith(b"diff --git "):
            fragment = selected.get(next(order, None))
            in_hunk = False
        elif fragment is not None and len(fragment) <= PROMPT_BYTES:
            if start and line.startswith(b"@@ "):
                in_hunk = True
            elif in_hunk and (not start or line.startswith((b"+", b"-"))):
                fragment.extend(line[:PROMPT_BYTES + 1 - len(fragment)])
        start = line.endswith(b"\n")


def _prompt(header, lines):
    files = _staged_files(header)
    prompt = bytearray(f"Staged files ({len(files)})\n".encode())
    selected = {}
    omitted = 0
    for number, item in enumerate(files, 1):
        line = (item["label"] + "\n").encode()
        if len(prompt) + len(line) > PROMPT_BYTES // 2:
            omitted += 1
            continue
        prompt.extend(line)
        if item["text"]:
            selected[number] = bytearray()
    if omitted:
        note = f"{omitted} file(s) omitted from model input"
        print(note, file=sys.stderr)
        prompt.extend((note + "\n").encode())

    _read_hunks(files, selected, lines)
    # Short changes leave more of the remaining budget for longer changes.
    for index, number in enumerate(sorted(selected, key=lambda n: len(selected[n]))):
        fragment = selected[number]
        prefix = f"\n[{number}]\n".encode()
        size = (PROMPT_BYTES - len(prompt)) // (len(selected) - index) - len(prefix)
        if size <= 0 or not fragment:
            print(f"[{number}] diff omitted", file=sys.stderr)
            continue
        content = fragment.decode(errors="replace").encode()
        if len(content) > size:
            print(f"[{number}] diff truncated", file=sys.stderr)
        prompt.extend(prefix + content[:size].decode(errors="ignore").encode())
    return prompt.decode()


def staged_prompt():
    """Keep the summary and patches in one Git snapshot, without buffering a huge patch."""
    args = [*READ_ONLY, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--no-color",
            "--no-relative", "--find-renames", "--submodule=short", "--raw", "--numstat",
            "-z", "--patch", "-U0"]
    with subprocess.Popen(args, env=_local_env(), stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        try:
            # Only the metadata terminator is a double NUL, even with newlines in names.
            header = bytearray()
            lines = iter(lambda: proc.stdout.readline(65536), b"")
            for line in lines:
                offset = max(0, len(header) - 1)
                header.extend(line)
                pos = header.find(b"\0\0", offset)
                if pos >= 0:
                    prompt = _prompt(bytes(header[:pos]), chain([header[pos + 2:]], lines))
                    break
            else:
                prompt = None
            if proc.wait():
                raise ValueError("Cannot read staged changes. Check git status")
            if not header:
                raise ValueError("No staged changes")
            if prompt is None:
                raise ValueError("Cannot read staged file summary")
            return prompt
        finally:
            if proc.poll() is None:
                proc.kill()
