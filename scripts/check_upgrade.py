"""Exercise published bottles on disposable GitHub-hosted macOS runners."""
from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import pty
import re
import secrets
import select
import socket
import time
import subprocess
import sys

TAP = "olzhiro4ka/askterm"
FORMULA = f"{TAP}/askterm"
SOURCE = "Formula/askterm.rb"
MODEL = Path.home() / "Library/Application Support/AskTerm/Qwen3-0.6B.asmbin"


def output(*cmd):
    return subprocess.check_output(cmd, text=True, stdin=subprocess.DEVNULL).strip()


def info():
    return json.loads(output("brew", "info", "--json=v2", FORMULA))["formulae"][0]


def previous_formula(tag):
    # Release tags pin the sources. The tap gains its bottle hashes later.
    tags = output("git", "tag", "--merged", "HEAD", "--sort=-version:refname").splitlines()
    releases = [item for item in tags if re.fullmatch(r"v\d+\.\d+\.\d+", item)]
    previous = releases[releases.index(tag) + 1]
    commits = output("git", "log", "--first-parent", "--format=%H", "--", SOURCE)
    for commit in commits.splitlines():
        formula = output("git", "show", f"{commit}:{SOURCE}")
        if re.search(r'^\s*tag:\s*"' + re.escape(previous) + '"', formula, re.M):
            return previous, formula + "\n"
    raise RuntimeError(f"No historical tap formula for {previous}")


def check_release(bottle):
    formula = info()
    version = formula["versions"]["stable"]
    tag = f"v{version}"
    source = formula["urls"]["stable"]
    assert source["tag"] == tag
    assert source["revision"] == output("git", "rev-parse", f"refs/tags/{tag}^{{commit}}")
    package = formula["bottle"]["stable"]["files"][bottle]
    assert f"/releases/download/{tag}/askterm-{version}.{bottle}.bottle" in package["url"]
    assert re.fullmatch("[a-f0-9]{64}", package["sha256"])
    return tag


def check_install(tag):
    assert output("askterm", "--version") == f"askterm {tag[1:]}"
    assert any(keg["version"] == tag[1:] and keg["poured_from_bottle"] for keg in info()["installed"])
    subprocess.run(["brew", "test", FORMULA], check=True)


def model_identity():
    stat = MODEL.stat()
    return stat.st_ino, stat.st_mtime_ns, output("shasum", "-a", "256", MODEL)


def check_chat():
    master, slave = pty.openpty()
    try:
        os.write(master, b"Hello\nHello again\n/clear\nHello\n/exit\n")
        chat = subprocess.check_output(["askterm", "chat", "-n", "12"], stdin=slave,
                                       text=True, timeout=90)
        turns = chat.split("> ")
        assert len(turns) == 6 and all(turns[index].strip() for index in (1, 2, 4))
        assert turns[1] == turns[4], "Greedy chat did not reset after /clear"
    finally:
        os.close(master)
        os.close(slave)


def wait_for_server(stream, port, timeout=30):
    deadline = time.monotonic() + timeout
    banner = b""
    while b"\n" not in banner and len(banner) < 4096:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([stream], [], [], remaining)[0]:
            raise TimeoutError("Timed out waiting for the local API to start")
        chunk = os.read(stream.fileno(), 4096 - len(banner))
        if not chunk:
            break
        banner += chunk
    if b"\n" not in banner or f"127.0.0.1:{port}".encode() not in banner.splitlines()[0]:
        raise RuntimeError("The local API did not announce the expected address")


def check_api():
    token = secrets.token_urlsafe(24)
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
    with subprocess.Popen(["askterm", "serve", str(port)], stdout=subprocess.PIPE,
                          env={**os.environ, "ASKTERM_API_KEY": token}) as server:
        try:
            wait_for_server(server.stdout, port)
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            for stream in (True, False):
                body = {"messages": [{"role": "user", "content": "Hello"}],
                        "stream": stream, "max_tokens": 12}
                with closing(HTTPConnection("127.0.0.1", port, timeout=60)) as conn:
                    conn.request("POST", "/v1/chat/completions", json.dumps(body), headers)
                    response = conn.getresponse()
                    assert response.status == 200
                    if stream:
                        assert response.read().rstrip().endswith(b"data: [DONE]")
                    else:
                        assert json.load(response)["choices"][0]["message"]["content"].strip()
        finally:
            server.terminate()


def upgrade(bottle):
    if os.getenv("RUNNER_ENVIRONMENT") != "github-hosted" or os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("This test installs and removes packages on a fresh GitHub-hosted runner")
    tag = check_release(bottle)
    previous, formula = previous_formula(tag)
    print(f"Checking {bottle} installation and {previous} to {tag} upgrade", flush=True)
    completion = Path(output("brew", "--prefix")) / "share/zsh/site-functions/_askterm"
    subprocess.run(["brew", "install", "--force-bottle", FORMULA], check=True)
    check_install(tag)
    if output("git", "ls-tree", "--name-only", tag, "--", "completions/_askterm"):
        assert completion.is_file()
        subprocess.run(["zsh", "-n", completion], check=True)
    subprocess.run(["brew", "uninstall", FORMULA], check=True)
    assert not os.path.lexists(completion)
    assert not MODEL.exists(), "Installing the package should not download weights"

    path = Path(output("brew", "--repository", TAP)) / SOURCE
    current = path.read_bytes()
    try:
        path.write_text(formula)
        subprocess.run(["brew", "install", FORMULA], check=True)
        assert output("askterm", "--version") == f"askterm {previous[1:]}"
        subprocess.run(["askterm", "setup"], check=True)
        before = model_identity()
    finally:
        path.write_bytes(current)
    subprocess.run(["brew", "upgrade", "--force-bottle", FORMULA], check=True)
    check_install(tag)
    assert model_identity() == before, "Upgrade replaced the model"
    assert output("askterm", "current") == "$ git branch --show-current"
    assert output("askterm", "ask", "Hello", "-n", "12")
    check_chat()
    check_api()
    assert model_identity() == before, "Inference replaced the model"


if __name__ == "__main__":
    upgrade(sys.argv[1])
