"""Offline installation checks. Never create a data directory or load weights into RAM."""
import os
import platform
import subprocess

import engine
import session
from common import safe


def diagnose():
    failures = []

    def check(label, healthy, detail, remedy):
        print(label, "ok" if healthy else "failed", safe(str(detail)))
        if not healthy:
            failures.append(label)
            print("  " + remedy)

    machine = platform.machine()
    check("Architecture", platform.system() == "Darwin" and machine == "arm64",
          machine, "Use a native arm64 terminal on Apple Silicon.")
    folder = engine.DATA
    while not folder.exists() and folder.parent != folder:
        folder = folder.parent
    check("Storage", folder.is_dir() and os.access(folder, os.R_OK | os.W_OK | os.X_OK),
          folder, "Restore read and write access to the AskTerm data directory.")

    try:
        model = engine.model_path()
        if model.is_file():
            with model.open("rb") as f:
                version = int.from_bytes(f.read(8)[4:8], "little")
        else:
            version = 2
        suffix, threads = engine.runtime(version)
    except (ValueError, OSError) as exc:
        check("Configuration", False, exc, "Check ASKTERM_MODEL, ASKTERM_THREADS and ASKTERM_PREFILL.")
        return 1

    exe = engine.executable(suffix)
    remedy = "Reinstall AskTerm or check ASKTERM_ENGINE."
    try:
        proc = subprocess.run([exe], capture_output=True, timeout=5)
        usage = proc.stderr + proc.stdout
        valid = proc.returncode == 2 and b"--tokens" in usage and b"--print-tokens" in usage
        if "ASKTERM_ENGINE" in os.environ:
            revision = "custom token CLI"
        else:
            revision = (engine.ROOT / "engine-version").read_text().strip()
            valid = valid and revision == engine.REVISION and b"--raw" in usage
        check("Engine", valid, f"{exe} ({revision}, {threads} thread(s))", remedy)
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        check("Engine", False, exc, remedy)
    try:
        session.library(suffix)
        check("Chat", True, f"libaskterm{suffix}.dylib", "")
    except (AttributeError, OSError) as exc:
        check("Chat", False, exc, "Reinstall AskTerm to restore the matching chat library.")
    if not model.is_file():
        print("Model missing", safe(str(model)), "— run askterm setup or select an installed model.")
        if "ASKTERM_MODEL" in os.environ or (engine.DATA / "default").exists():
            failures.append("Model")
    elif "Chat" not in failures:
        try:
            version = engine.validate_model(model)
            check("Model", True, f"{model} (v{version})", "")
        except (ValueError, OSError) as exc:
            check("Model", False, exc, "Select a compatible model with askterm models use NAME.")
    else:
        print("Model unchecked", safe(str(model)), "— repair the chat library first.")
    return int(bool(failures))
