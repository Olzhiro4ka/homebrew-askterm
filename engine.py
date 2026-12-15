"""Local Qwen3 inference via the llm.asm ARM64 token CLI."""
import codecs
import heapq
import mmap
import os
from pathlib import Path
import select
import struct
import subprocess

REVISION = "e86dcc8+79c1ca4+0ea94c3+4792ea0"
ROOT = Path(__file__).resolve().parent
ENGINE = Path(os.getenv("ASKTERM_ENGINE", ROOT / "asm-llm")).expanduser().resolve()
DATA = Path.home() / "Library/Application Support/AskTerm"
MODEL_NAMES = ("0.6B", "1.7B", "4B", "0.6B-q4", "1.7B-q4", "4B-q4")
ROLES = {"system": 8948, "user": 872, "assistant": 77091}


def model_path():
    if os.environ.get("ASKTERM_MODEL"):
        return Path(os.environ["ASKTERM_MODEL"]).expanduser().resolve()
    try:
        name = (DATA / "default").read_text(encoding="ascii").strip()
    except FileNotFoundError:
        name = "0.6B"
    if name not in MODEL_NAMES:
        raise ValueError("Invalid default model. Run askterm models use 0.6B")
    return DATA / f"Qwen3-{name}.asmbin"


def runtime(version, prompt_tokens=None):
    """Keep explicit engine paths compatible with the original token CLI."""
    custom = "ASKTERM_ENGINE" in os.environ
    if version == 4:
        return "-q4", 1
    threads = os.environ.get("ASKTERM_THREADS", "1" if custom else "2")
    if threads not in ("1", "2", "4"):
        raise ValueError("ASKTERM_THREADS must be 1, 2 or 4")
    # Batching has setup overhead on short requests. A chat session
    # keeps the same library for all turns, regardless of their length.
    short = prompt_tokens is not None and prompt_tokens < 32
    prefill = os.environ.get("ASKTERM_PREFILL", "0" if custom or short else "1")
    if prefill not in ("0", "1"):
        raise ValueError("ASKTERM_PREFILL must be 0 or 1")
    return "-prefill" if prefill == "1" else "", int(threads)


def executable(suffix):
    if "ASKTERM_ENGINE" in os.environ:
        return ENGINE
    return ROOT / ("asm-llm" + suffix)


def validate_model(path):
    import session
    with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        tok = Tokenizer(data)
        lib = session.library(runtime(tok.version)[0])
        if lib.askterm_open(os.fsencode(path), 1):
            raise ValueError("Incompatible or damaged model. Reinstall with askterm models install")
        lib.askterm_close()
        return tok.version


def model_version(data):
    if len(data) < 128 or data[:4] != b"ASML":
        raise ValueError("Invalid .asmbin header")
    version = struct.unpack_from("<I", data, 4)[0]
    flags = struct.unpack_from("<I", data, 60)[0]
    size = struct.unpack_from("<Q", data, 104)[0]
    if not 128 <= size <= len(data) or not flags & 2:
        raise ValueError("Truncated or incompatible Qwen3 model")
    if version == 4:
        mask = struct.unpack_from("<I", data, 120)[0]
        if (flags & ~31 or not flags & 4 or not flags & 24 or (flags & 16 and not flags & 1)
                or mask > 127 or (mask and not flags & 8)
                or mask & 7 not in (0, 7) or mask & 48 not in (0, 48)):
            raise ValueError("Invalid Q4_0 flags or projection mask")
    elif version not in (1, 2) or flags & ~7:
        raise ValueError("Expected Qwen3 Q8_0 v1/v2 or Q4_0 v4")
    return version


class Tokenizer:
    """Ranked byte-pair merges using the tables packed by export_weights.py."""

    def __init__(self, data):
        self.data = data
        self.version = model_version(data)
        self.vocab, self.context = struct.unpack_from("<II", data, 32)
        base, end = struct.unpack_from("<QQ", data, 64)
        if not 128 <= base <= end - 64 <= len(data) - 64 or self.vocab <= 151668 or not self.context:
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

    def prompt(self, messages, count, *, encode=None):
        encode = encode or self.encode
        ids = []
        for role, text in messages:
            ids.extend([151644, ROLES[role], 198, *encode(text), 151645, 198])
        ids.extend((151644, 77091, 198, 151667, 271, 151668, 271))
        if len(ids) > 8192 or len(ids) + count - 1 > self.context:
            raise ValueError("Context full. Shorten the input or use /clear")
        return ids


def generate(messages, count=128, *, require_eos=False, stats=None, cancelled=None):
    model = model_path()
    if not model.is_file():
        raise ValueError("No model. Run askterm setup or set ASKTERM_MODEL")
    with model.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        tok = Tokenizer(data)
        ids = tok.prompt(messages, count)
        suffix, threads = runtime(tok.version, len(ids))
        exe = executable(suffix)
        if not exe.is_file():
            raise ValueError("Missing asm-llm engine. Reinstall askterm or set ASKTERM_ENGINE")
        args = [exe, "-m", model, "--tokens", ",".join(map(str, ids)),
                "-n", str(count), "--print-tokens"]
        if threads > 1:
            args.extend(["-t", str(threads)])
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE, bufsize=0) as process:
            try:
                stream = process.stderr

                def read_byte():
                    if cancelled is not None:
                        while not cancelled():
                            if select.select([stream], [], [], 0.1)[0]:
                                break
                        else:
                            raise ConnectionAbortedError
                    return stream.read(1)

                if any(read_byte() != bytes([b]) for b in b"GEN_TOKENS:"):
                    raise ValueError("Engine rejected model or request")
                emitted = 0
                number = bytearray()
                while True:
                    c = read_byte()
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
