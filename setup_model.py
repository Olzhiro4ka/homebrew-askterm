"""Install pinned Qwen3 snapshots and select the local default model."""
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import engine
from engine import DATA, ROOT
from common import safe

TOKENIZER = {
    "tokenizer_config.json": (9732, "d5d09f07b48c3086c508b30d1c9114bd1189145b74e982a265350c923acd8101"),
    "tokenizer.json": (11422654, "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4"),
}
SNAPSHOTS = {
    "0.6B": ("c1899de289a04d12100db370d81485cdf75e47ca", {
        **TOKENIZER,
        "config.json": (726, "660db3b73d788119c04535e48cf9be5f55bc3100841a718637ae695b442f27dd"),
        "model.safetensors": (1503300328, "f47f71177f32bcd101b7573ec9171e6a57f4f4d31148d38e382306f42996874b"),
    }),
    "1.7B": ("70d244cc86ccca08cf5af4e1e306ecf908b1ad5e", {
        **TOKENIZER,
        "config.json": (726, "1ddb5b89ebc90dcb417a45c213d818577e65976454d29385c8f6140771d95197"),
        "model.safetensors.index.json": (
            25605, "0d660e94b165eb912669a5249dff44b83188c4777a07ddb9611fb78d91b0578d"),
        "model-00001-of-00002.safetensors": (
            3441185608, "169ad53ec313c3a34b06c0809216e4fc072cce444a5d4ff2b59690d064130ed5"),
        "model-00002-of-00002.safetensors": (
            622329984, "912becff8d60672aa8628ef08c05898d9adf17c2ad4ae3caf99b065622fdeff9"),
    }),
    "4B": ("1cfa9a7208912126459214e8b04321603b3df60c", {
        **TOKENIZER,
        "config.json": (726, "8ba006f74fecfaaeb392872a60f4a480e7ec9860153d2e1b769ec81f9a147f8a"),
        "model.safetensors.index.json": (
            32819, "6dc0981b8829fead746441f68f38f24c5ca4a3a66351f652c26c6df0efc43ab2"),
        "model-00001-of-00003.safetensors": (
            3957900840, "328a91d3122359d5547f9d79521205bc0a46e1f79a792dfe650e99fc2d651223"),
        "model-00002-of-00003.safetensors": (
            3987450520, "6cd087b316306a68c562436b5492edbcf6e16c6dba3a1308279caa5a58e21ca5"),
        "model-00003-of-00003.safetensors": (
            99630640, "e4bf436957184f4eeb86a80e9db394503f1f56446b2e6b7edeac5b81470f4ca1"),
    }),
}
# export_weights.asmbin_size for the pinned snapshots and their shared tokenizer.
OUTPUT_BYTES = {
    "0.6B": 643469504, "1.7B": 1838448832, "4B": 4284422336,
    "0.6B-q4": 345477312, "1.7B-q4": 978223296, "4B-q4": 2273286336,
}


def fetch(directory, name, size, digest, base=None):
    dest = directory / name
    if dest.is_symlink():
        raise ValueError("Refusing a symbolic link in the model download cache")
    # curl can continue an interrupted large download on the next setup.
    if not dest.exists() or dest.stat().st_size < size:
        if base is None:
            base = f"https://huggingface.co/Qwen/Qwen3-0.6B/resolve/{SNAPSHOTS['0.6B'][0]}"
        print(f"Downloading {name}", flush=True)
        subprocess.run(["/usr/bin/curl", "-q", "--fail", "--location", "--proto", "=https",
                        "--retry", "4", "--retry-all-errors", "--continue-at", "-",
                        "--output", dest, f"{base}/{name}?download=true"], check=True)
    with dest.open("rb") as f:
        if dest.stat().st_size != size or hashlib.file_digest(f, "sha256").hexdigest() != digest:
            dest.unlink()
            raise ValueError(f"Checksum mismatch for {name}. Retry the installation")


def _validate(path, name):
    version = engine.validate_model(path)
    if (version == 4) != name.endswith("-q4"):
        raise ValueError(f"Unexpected quantization for {name}")


def _mib(size):
    return f"{size / (1 << 20):,.1f} MiB"


def _install(name, target):
    q4 = name.endswith("-q4")
    engine.runtime(4 if q4 else 2)
    if target.is_file():
        try:
            _validate(target, name)
        except ValueError:
            print("Existing model failed validation. Preparing a replacement.")
        else:
            print(f"Already installed at {safe(str(target))}")
            return
    exporter = ROOT / "export_weights.py"
    if not exporter.is_file():
        raise ValueError("Missing model exporter. Run setup from the Homebrew installation")
    family = name.removesuffix("-q4")
    revision, files = SNAPSHOTS[family]
    cache = DATA / revision
    if cache.is_symlink():
        raise ValueError("Refusing a symbolic link as the model download cache")
    cache.mkdir(exist_ok=True, mode=0o700)
    missing = sum(max(0, size - (cache / file).stat().st_size) if (cache / file).is_file() else size
                  for file, (size, _) in files.items())
    free = shutil.disk_usage(DATA).free
    print(f"Qwen3-{name}  Download remaining {_mib(missing)}  "
          f"Converted {_mib(OUTPUT_BYTES[name])}  Free {_mib(free)}", flush=True)
    if free < missing + OUTPUT_BYTES[name]:
        raise ValueError("Not enough space for the download and conversion")
    base = f"https://huggingface.co/Qwen/Qwen3-{family}/resolve/{revision}"
    with tempfile.TemporaryDirectory(dir=DATA) as tmp:
        # Only verified files may be visible to the exporter's shard discovery.
        for file, spec in files.items():
            fetch(cache, file, *spec, base=base)
            os.link(cache / file, Path(tmp) / file)
        out = Path(tmp) / "model.asmbin"
        args = [sys.executable, "-Es", exporter, "--model-dir", tmp, "--out", out]
        if q4:
            args.extend(["--quant", "q4_0", "--embed-quant", "q4_0"])
        subprocess.run(args, check=True)
        _validate(out, name)
        os.replace(out, target)
    for file in files:
        (cache / file).unlink(missing_ok=True)
    print(f"Model ready at {safe(str(target))}")


def _select(name, target):
    if not target.is_file():
        raise ValueError(f"Install this model first with askterm models install {name}")
    _validate(target, name)
    with tempfile.TemporaryDirectory(dir=DATA) as tmp:
        choice = Path(tmp) / "default"
        choice.write_text(name + "\n", encoding="ascii")
        os.replace(choice, DATA / "default")
    print(f"Default model set to {name}")
    if os.environ.get("ASKTERM_MODEL"):
        print("ASKTERM_MODEL overrides this choice until unset.")


def _list():
    try:
        active = engine.model_path()
    except ValueError:
        print("Invalid default. Choose an installed model with askterm models use NAME.", file=sys.stderr)
        active = None
    if os.environ.get("ASKTERM_MODEL"):
        print("ASKTERM_MODEL overrides the default.")
    for name in engine.MODEL_NAMES:
        path = DATA / f"Qwen3-{name}.asmbin"
        installed = path.is_file()
        status = "installed" if installed else "available"
        size = path.stat().st_size if installed else OUTPUT_BYTES[name]
        print(f"{'*' if path == active else ' '} {name:8}  {status}  {_mib(size)}")


def models(rest):
    if not rest or rest == ["list"]:
        _list()
        return 0
    if len(rest) != 2 or rest[0] not in ("install", "use"):
        raise ValueError("Use askterm models list, models install NAME or models use NAME")
    action, name = rest
    if name not in engine.MODEL_NAMES:
        raise ValueError("Choose one of " + ", ".join(engine.MODEL_NAMES))
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = DATA / f"Qwen3-{name}.asmbin"
    with (DATA / "setup.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another model operation is in progress") from None
        if action == "install":
            _install(name, target)
        else:
            _select(name, target)
    return 0


def setup():
    return models(["install", "0.6B"])
