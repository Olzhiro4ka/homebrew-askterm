"""Install a verified Qwen3 snapshot without distributing weights in the tap."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from engine import DATA, ROOT

REV = "c1899de289a04d12100db370d81485cdf75e47ca"
BASE = f"https://huggingface.co/Qwen/Qwen3-0.6B/resolve/{REV}"
FILES = {
    "config.json": (726, "660db3b73d788119c04535e48cf9be5f55bc3100841a718637ae695b442f27dd"),
    "tokenizer_config.json": (9732, "d5d09f07b48c3086c508b30d1c9114bd1189145b74e982a265350c923acd8101"),
    "tokenizer.json": (11422654, "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4"),
    "model.safetensors": (1503300328, "f47f71177f32bcd101b7573ec9171e6a57f4f4d31148d38e382306f42996874b"),
}


def fetch(directory, name, size, digest):
    dest = directory / name
    # curl can continue an interrupted large download on the next setup.
    if not dest.exists() or dest.stat().st_size < size:
        print(f"Downloading {name}", flush=True)
        subprocess.run(["/usr/bin/curl", "-q", "--fail", "--location", "--proto", "=https",
                        "--retry", "4", "--retry-all-errors", "--continue-at", "-",
                        "--output", dest, f"{BASE}/{name}?download=true"], check=True)
    with dest.open("rb") as f:
        if dest.stat().st_size != size or hashlib.file_digest(f, "sha256").hexdigest() != digest:
            dest.unlink()
            raise ValueError(f"Checksum mismatch for {name}. Run setup again")


def setup():
    import fcntl

    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = DATA / "Qwen3-0.6B.asmbin"
    with (DATA / "setup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if target.is_file():
            print(f"Already installed at {target}")
            return
        cache = DATA / REV
        cache.mkdir(exist_ok=True, mode=0o700)
        for name, spec in FILES.items():
            fetch(cache, name, *spec)
        with tempfile.TemporaryDirectory(dir=DATA) as tmp:
            out = Path(tmp) / "model.asmbin"
            subprocess.run([sys.executable, "-Es", ROOT / "export_weights.py", "--model-dir",
                            cache, "--out", out], check=True)
            os.replace(out, target)
        for name in FILES:
            (cache / name).unlink()
        print(f"Model ready at {target}")
