"""Local Qwen3 inference via the llm.asm ARM64 token CLI."""
import codecs
import heapq
import mmap
import os
from pathlib import Path
import struct
import subprocess

ROOT = Path(__file__).resolve().parent
ENGINE = Path(os.getenv("ASKTERM_ENGINE", ROOT / "asm-llm")).expanduser().resolve()
DATA = Path.home() / "Library/Application Support/AskTerm"
MODEL = Path(os.getenv("ASKTERM_MODEL", DATA / "Qwen3-0.6B.asmbin")).expanduser().resolve()
ROLES = {"system": 8948, "user": 872, "assistant": 77091}


class Tokenizer:
    """Ranked byte-pair merges using the tables packed by export_weights.py."""

    def __init__(self, data):
        self.data = data
        if len(data) < 128 or data[:4] != b"ASML" or struct.unpack_from("<I", data, 4)[0] not in (1, 2):
            raise ValueError("Expected a Qwen3 Q8_0 .asmbin model (v1/v2)")
        self.vocab, self.context = struct.unpack_from("<II", data, 32)
        base, end = struct.unpack_from("<QQ", data, 64)
        if not 128 <= base <= end - 64 <= len(data) - 64 or self.vocab <= 151668:
            raise ValueError("Invalid Qwen3 tokenizer header")
        b2t, self.offsets, self.raw, self.table = (
            base + off for off in struct.unpack_from("<4Q", data, base)
        )
        if not (base + 64 <= b2t and b2t + 1024 <= self.offsets
                and self.offsets + 4 * (self.vocab + 1) <= self.raw
                and self.raw <= self.table and self.table + 8388608 <= end):
            raise ValueError("Invalid tokenizer table bounds")
        self.ids = struct.unpack_from("<256I", data, b2t)
        if max(self.ids) >= self.vocab:
            raise ValueError("Invalid byte alphabet")

    def piece(self, token):
        if not 0 <= token < self.vocab:
            raise ValueError("Invalid output token")
        lo, hi = struct.unpack_from("<II", self.data, self.offsets + token * 4)
        if not lo <= hi <= self.table - self.raw or hi - lo > 16384:
            raise ValueError("Bad token offsets")
        return self.data[self.raw + lo:self.raw + hi]

    def merge(self, a, b):
        key = (a << 32) | b
        slot = (key * 0x9E3779B97F4A7C15 & 0xffffffffffffffff) >> 45
        for _ in range(128):
            found, token, rank = struct.unpack_from("<QII", self.data, self.table + slot * 16)
            if rank == 0xffffffff:
                return None
            if found == key:
                if token >= self.vocab:
                    raise ValueError("Invalid merge target")
                return rank, token
            slot = (slot + 1) & 0x7ffff
        return None

    def encode(self, text):
        ids = [self.ids[b] for b in text.encode()]
        n = len(ids)
        if n > 65536:
            raise ValueError("Message too long")
        prev = list(range(-1, n))
        nxt = list(range(1, n + 1))
        queue = []

        def offer(i):
            if i >= 0 and nxt[i] < n:
                j = nxt[i]
                pair = self.merge(ids[i], ids[j])
                if pair:
                    heapq.heappush(queue, (pair[0], i, j, ids[i], ids[j], pair[1]))

        for i in range(n):
            offer(i)
        while queue:
            _, i, j, a, b, token = heapq.heappop(queue)
            if ids[i] != a or ids[j] != b or nxt[i] != j:
                continue
            ids[i], ids[j] = token, None
            nxt[i] = nxt[j]
            if nxt[i] < n:
                prev[nxt[i]] = i
            offer(prev[i])
            offer(i)
        return [i for i in ids if i is not None]

    def prompt(self, messages, count):
        ids = []
        for role, text in messages:
            ids.extend([151644, ROLES[role], 198, *self.encode(text), 151645, 198])
        ids.extend((151644, 77091, 198, 151667, 271, 151668, 271))
        if len(ids) > 8192 or len(ids) + count - 1 > self.context:
            raise ValueError("Context full. Shorten the input or use /clear")
        return ids


def generate(messages, count=128, *, require_eos=False, stats=None):
    if not MODEL.is_file():
        raise ValueError("No model. Run askterm setup or set ASKTERM_MODEL")
    if not ENGINE.is_file():
        raise ValueError("Missing asm-llm engine. Reinstall askterm or set ASKTERM_ENGINE")
    with MODEL.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        tok = Tokenizer(data)
        ids = tok.prompt(messages, count)
        args = [ENGINE, "-m", MODEL, "--tokens", ",".join(map(str, ids)),
                "-n", str(count), "--print-tokens"]
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE) as process:
            try:
                stream = process.stderr
                if stream.read(11) != b"GEN_TOKENS:":
                    raise ValueError("Engine rejected model or request")
                emitted = 0
                number = bytearray()
                while True:
                    c = stream.read(1)
                    if c in (b",", b"\n"):
                        if number:
                            emitted += 1
                            yield decoder.decode(tok.piece(int(number)))
                            number.clear()
                        if c == b"\n":
                            break
                    elif c.isdigit() and len(number) < 10:
                        number.extend(c)
                    else:
                        raise ValueError("Incomplete engine output")
                if process.wait():
                    raise ValueError("Inference failed")
                if stats is not None:
                    stats["finish_reason"] = "length" if emitted >= count else "stop"
                if require_eos and emitted >= count:
                    raise ValueError("Model reached the token limit. Try a shorter request")
                yield decoder.decode(b"", final=True)
            finally:
                if process.poll() is None:
                    process.kill()
