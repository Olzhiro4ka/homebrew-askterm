"""Compare greedy engine builds with identical, public, synthetic prompts on macOS."""
import argparse
import mmap
import os
from pathlib import Path
import select
import statistics
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import engine


def measure(exe, model, ids, threads, count=12):
    argv = [exe, "-m", model, "--tokens", ",".join(map(str, ids)), "-n", str(count), "--print-tokens"]
    if threads:
        argv.extend(["-t", str(threads)])
    start = time.perf_counter()
    with subprocess.Popen(argv, stderr=subprocess.PIPE, bufsize=0) as proc:
        if not select.select([proc.stderr], [], [], 90)[0]:
            proc.kill()
            raise TimeoutError("No first token within 90 seconds")
        prefix = proc.stderr.read(11)
        stamps = []
        numbers = []
        buf = bytearray()
        while byte := proc.stderr.read(1):
            if byte in (b",", b"\n") and buf:
                numbers.append(int(buf))
                buf.clear()
            elif byte.isdigit():
                if not buf:
                    stamps.append(time.perf_counter())
                buf.extend(byte)
        _, status, usage = os.wait4(proc.pid, 0)
        proc.returncode = os.waitstatus_to_exitcode(status)
        end = time.perf_counter()
        if proc.returncode or prefix != b"GEN_TOKENS:" or len(numbers) < 2:
            raise RuntimeError(f"Invalid generation from {exe}")
        return numbers, ((stamps[0]-start)*1000, (end-start)*1000,
                         (len(stamps)-1)/(stamps[-1]-stamps[0]), usage.ru_maxrss/2**20)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--selected", action="store_true", help="measure only prefill with two threads for Q8")
    parser.add_argument("--compact", action="store_true", help="use a raw Git prefix and three decode steps")
    parser.add_argument("--long", action="store_true", help="include a longer Git scenario in the input")
    args = parser.parse_args()
    if args.long and args.compact:
        parser.error("--long and --compact are mutually exclusive")
    if args.runs < 1:
        parser.error("--runs must be positive")
    configs = [(args.baseline, None)] if args.baseline else []
    with args.model.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        tok = engine.Tokenizer(data)
        if data[4] == 4:
            configs.append((args.directory / "asm-llm-q4", None))
        elif args.selected:
            configs.append((args.directory / "asm-llm-prefill", 2))
        else:
            configs.extend((args.directory / name, t) for name in ("asm-llm", "asm-llm-prefill")
                           for t in (1, 2, 4))
        prompt = "Git command to show the current branch. Command only."
        if args.long:
            prompt = ("I am reviewing a local repository. My working tree includes a partially staged "
                      "file, a renamed directory and several untracked test files. I only need to know "
                      "the branch name. Do not fetch anything or modify the index. " + prompt)
        ids = tok.encode("git branch") if args.compact else tok.prompt([("user", prompt)], 12)
        ref = None
        print("variant threads first_launch_ms(ttft,total) repeat_ms(ttft,total) tok/s RSS_MiB")
        for exe, threads in configs:
            samples = []
            for i in range(args.runs+1):
                numbers, metrics = measure(exe, args.model, ids, threads, 3 if args.compact else 12)
                print("sample", exe.name, threads, i, *(round(x, 2) for x in metrics), flush=True)
                if ref is None:
                    ref = numbers
                    print("input", ids, "output", numbers, repr(b"".join(map(tok.piece, ref)).decode(errors="replace")))
                if numbers != ref:
                    raise RuntimeError(f"Token mismatch for {exe}, {threads}: {numbers}")
                samples.append(metrics)
            medians = map(statistics.median, zip(*samples[1:]))
            print(exe, threads, *(round(m, 1) for m in (*samples[0][:2], *medians)), flush=True)
        if args.compact:
            return
        exe, threads = configs[-1]
        ids = tok.prompt([("user", "Как показать последние пять коммитов Git? Только команда.")], 12)
        numbers, _ = measure(exe, args.model, ids, threads)
        print("RU", repr(b"".join(map(tok.piece, numbers)).decode(errors="replace")))


if __name__ == "__main__":
    main()
