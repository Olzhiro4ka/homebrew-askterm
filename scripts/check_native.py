"""Exercise the actual chat ABI on a tiny synthetic fixture built by build-local.sh."""
import ctypes
import mmap
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "build/libexec"))
import engine
import session


def check(model, suffix, threads):
    lib = session.library(suffix)
    if suffix != "-q4":
        lib.askterm_threads(threads)
    with model.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        chat = session.Chat(data, lib, "Brief", 0, None, prefill=suffix == "-prefill")
        assert lib.askterm_open(os.fsencode(model), chat.limit) == 0
        try:
            # Compare the same five IDs at zero and at an unaligned cursor.
            snapshots = []
            for start in (0, 5):
                if suffix == "-prefill":
                    lib.askterm_batch((ctypes.c_uint32 * 4)(1, 2, 3, 4), start, 0, 4)
                    logits = lib.askterm_batch((ctypes.c_uint32 * 1)(5), start + 4, 1, 1)
                else:
                    for offset, token in enumerate((1, 2, 3, 4, 5)):
                        logits = lib.askterm_step(token, start + offset, int(offset == 4))
                snapshots.append(ctypes.string_at(logits, chat.tok.vocab * ctypes.sizeof(ctypes.c_float)))
            for text in ("Hello!", "Привет 🙂", "Привет 猫 😀", "a" * 512, "a\0b"):
                assert chat.encode(text) == chat.tok.encode(text)
            tokens = []
            turn = chat.tok.piece

            def record(token):
                tokens.append(token)
                return turn(token)

            chat.tok.piece = record
            prompt = chat.tok.prompt([("system", "Brief"), ("user", "Hi")], 4)
            args = [engine.ROOT / ("asm-llm" + suffix), "-m", model, "--tokens",
                    ",".join(map(str, prompt)), "-n", "4", "--print-tokens"]
            if threads > 1:
                args.extend(["-t", str(threads)])
            reference = subprocess.run(args, check=True, capture_output=True, timeout=30)
            list(chat.turn("Hi", 4))
            assert reference.stderr == ("GEN_TOKENS:" + ",".join(map(str, tokens)) + "\n").encode()
            first = tokens.copy()
            pos = chat.position
            list(chat.turn("Again", 4))
            assert chat.position > pos
            follow_up = tokens[len(first):]
            chat.position = 0
            tokens.clear()
            list(chat.turn("Hi", 4))
            assert (tokens, chat.position) == (first, pos)
            return first, follow_up, snapshots
        finally:
            lib.askterm_close()


if __name__ == "__main__":
    q8, q4 = map(Path, sys.argv[1:])
    reference = check(q8, "", 1)
    for variant in ("", "-prefill"):
        for workers in (1, 2, 4):
            assert check(q8, variant, workers) == reference
    check(q4, "-q4", 1)
    print("PASS native encode, CLI/chat token parity, follow-up and reset")
