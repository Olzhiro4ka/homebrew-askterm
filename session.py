"""One interactive session sharing the native engine's key/value cache."""
import codecs
import ctypes as c
import heapq
import math
import mmap
import os
import random
import struct

import engine


def sample(scores, temperature, rng):
    # A bounded top-40 distribution avoids overflow at small temperatures.
    best = heapq.nlargest(40, enumerate(scores), key=lambda x: x[1])
    if not best or not all(math.isfinite(value) for _, value in best):
        raise ValueError("Non-finite model scores")
    weights = [math.exp((value - best[0][1]) / temperature) for _, value in best]
    return rng.choices(best, weights=weights, k=1)[0][0]


def library(suffix=""):
    lib = c.CDLL(str(engine.ROOT / f"libaskterm{suffix}.dylib"))
    vector = c.POINTER(c.c_float)
    lib.askterm_open.argtypes = [c.c_char_p, c.c_uint64]
    lib.askterm_open.restype = c.c_int64
    lib.askterm_encode.argtypes = [c.c_char_p, c.POINTER(c.c_uint32)]
    lib.askterm_encode.restype = c.c_uint64
    lib.askterm_close.argtypes = []
    lib.askterm_close.restype = None
    lib.askterm_step.argtypes = [c.c_uint64] * 3
    lib.askterm_step.restype = vector
    lib.askterm_argmax.argtypes = [vector, c.c_uint64]
    lib.askterm_argmax.restype = c.c_uint64
    if suffix != "-q4":
        lib.askterm_threads.argtypes = [c.c_uint64]
        lib.askterm_threads.restype = c.c_int64
    if suffix == "-prefill":
        lib.askterm_batch.argtypes = [c.POINTER(c.c_uint32)] + [c.c_uint64] * 3
        lib.askterm_batch.restype = vector
    return lib


class Chat:
    def __init__(self, data, lib, system, temperature, seed, *, prefill=False):
        self.tok = engine.Tokenizer(data)
        self.prefill = prefill
        self.lib = lib
        self.system = system
        self.limit = min(8192, self.tok.context)
        self.temperature = temperature
        self.rng = random.Random(seed)
        self.eos = struct.unpack_from("<II", data, 48)
        self.position = 0

    def encode(self, text):
        # The assembly BPE scans all pairs at each merge. Use the heap for
        # long messages and preserve embedded NULs without C-string truncation.
        raw = text.encode()
        if not raw or len(raw) > 512 or b"\0" in raw:
            return self.tok.encode(text)
        ids = (c.c_uint32 * 8192)()
        size = self.lib.askterm_encode(raw, ids)
        if not 0 < size <= len(raw):
            raise ValueError("Invalid native tokenizer output")
        return ids[:size]

    def turn(self, prompt, count):
        messages = [("user", prompt)]
        if not self.position:
            messages.insert(0, ("system", self.system))
        ids = self.tok.prompt(messages, count, encode=self.encode)
        if self.position + len(ids) + count + 2 > self.limit:
            raise ValueError("Context full. Shorten the message or use /clear")
        # Commit position after the complete turn. Interrupted work beyond
        # the previous cursor can be overwritten on the next request.
        pos = self.position

        def step(token, predict):
            nonlocal pos
            if token >= self.tok.vocab or pos >= self.limit:
                raise ValueError("Invalid token or context position")
            result = self.lib.askterm_step(token, pos, int(predict))
            pos += 1
            return result

        if self.prefill:
            for i in range(0, len(ids), 4):
                group = ids[i:i + 4]
                if any(not 0 <= token < self.tok.vocab for token in group):
                    raise ValueError("Invalid input token")
                batch = (c.c_uint32 * len(group))(*group)
                logits = self.lib.askterm_batch(batch, pos, int(i + len(group) == len(ids)), len(group))
                pos += len(group)
        else:
            for i, token in enumerate(ids):
                logits = step(token, i == len(ids) - 1)
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        for i in range(count):
            if self.temperature:
                token = sample(logits[:self.tok.vocab], self.temperature, self.rng)
            else:
                token = self.lib.askterm_argmax(logits, self.tok.vocab)
            if token in self.eos:
                break
            yield decoder.decode(self.tok.piece(token))
            logits = step(token, i + 1 < count)
        step(151645, False)
        step(198, False)
        self.position = pos
        yield decoder.decode(b"", final=True)


def interactive(system, count, temperature, seed, display):
    model = engine.model_path()
    if not model.is_file():
        raise ValueError("Run askterm setup before using chat")
    with model.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        suffix, threads = engine.runtime(engine.model_version(data))
        lib = library(suffix)
        if suffix != "-q4":
            lib.askterm_threads(threads)
        chat = Chat(data, lib, system, temperature, seed, prefill=suffix == "-prefill")
        if not chat.limit or lib.askterm_open(os.fsencode(model), chat.limit):
            raise ValueError("Model rejected by llm.asm")
        try:
            print("Local session. /clear resets history, /exit quits.")
            while True:
                try:
                    prompt = input("> ").strip()
                except EOFError:
                    print()
                    return
                if prompt == "/exit":
                    return
                if prompt == "/clear":
                    chat.position = 0
                elif prompt:
                    try:
                        for piece in chat.turn(prompt, count):
                            print(display(piece), end="", flush=True)
                        print()
                    except KeyboardInterrupt:
                        print("\nTurn cancelled.")
                    except ValueError as exc:
                        print(display(str(exc)))
        finally:
            lib.askterm_close()
