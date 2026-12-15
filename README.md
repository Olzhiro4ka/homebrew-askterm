# AskTerm

A local terminal assistant for Apple Silicon. Preview Git commands in English
or Russian, draft commit messages from staged changes, and ask questions
about piped text. Common commands work immediately, even offline.

## Install

On an arm64 Mac with Homebrew and Xcode Command Line Tools, run

```sh
brew install olzhiro4ka/askterm/askterm
askterm current
askterm "покажи ветки" --run
```

Update AskTerm with `brew update && brew upgrade askterm`. Check paths with
`askterm doctor`. Run `askterm --help` to see the built-ins.

## Git and shell

```sh
askterm status
askterm new feat/search --run
askterm switch main --run
askterm staged --run
askterm commit "Add search filters" --run
askterm "покажи текущую ветку"
askterm "свободное место" --run
```

Each command is a preview until you add `--run` and confirm at an
interactive terminal. Only built-ins can run. They pass arguments directly
to system programs. Git commits include only files you staged yourself.
Use trusted repositories. Normal Git configuration, pagers and hooks apply.

## Optional local Qwen3

```sh
askterm setup
askterm "list the 10 largest files in the current folder"
askterm suggest-commit
git diff | askterm ask "Объясни изменения"
askterm chat
```

Setup downloads [Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B)
from Hugging Face, checks each SHA-256 digest and converts the weights
locally. Allow about 2.5 GB during conversion. The resulting Q8_0 file is
about 614 MiB. Rerun setup after an interrupted download. See the upstream
model card and Apache 2.0 license. Model weights stay outside Homebrew in
`~/Library/Application Support/AskTerm` across upgrades and uninstall.
If you already have a compatible model, move it into this directory as
`Qwen3-0.6B.asmbin` before setup to reuse it without downloading.
Set `ASKTERM_MODEL` to use your own trusted Qwen3 Q8_0 v1/v2 .asmbin file.

After setup, inference runs locally. No prompts or repository contents go
to a model service. The assistant reads a diff only for `suggest-commit`
(first 4000 staged bytes) or when you pipe it into `ask` (up to 16384
characters). Treat generated commands as untrusted text. Always inspect
them before pasting. A small model can misunderstand a request. Generated
commands are preview-only, even with `--run`.

Chat keeps up to 8192 tokens in a local in-memory key/value cache.
The CLI reuses earlier turns without sending them to any service.
Use `/clear` to restart at position zero and `/exit` to free the session.
Use `askterm chat --temperature 0.6 --seed 42` for top-40 sampling.
Set a custom instruction with `--system "Answer in Russian"` for chat or ask. Input is limited to 8192
tokens including the Qwen3 template. Generation defaults to 128 tokens.
Change it with `-n 256`. Decoding defaults to greedy. The built-in BPE encoder
uses whole-message merges like the default llm.asm CPU encoder.

## Engine and development

Homebrew builds the native DotProd executable and installs the exporter
from [alesha-pro/llm.asm](https://github.com/alesha-pro/llm.asm/tree/db1c05124aa4dfb250560f8518cd8adb46e703fe).
The formula pins the source archive by SHA-256. The engine is MIT licensed
by Alexey Fateev. See LICENSE.llm.asm. This tap is an independent project.
The launcher uses Python 3.14. NumPy is needed for model conversion.

```sh
python3 -B -m unittest discover -s tests
ASKTERM_ENGINE=/path/to/asm-llm ASKTERM_MODEL=/path/to/model.asmbin python3 askterm.py ask "Hello"
```

## Local API

`askterm serve` listens only at `http://127.0.0.1:8765/v1`. Copy the
generated session key into your client as its API key, or set
`ASKTERM_API_KEY` to a private random value of at least 16 characters.
Use model name `askterm`, temperature 0, and text messages. The server
accepts one request at a time. Stop with Ctrl-C.

The supported OpenAI-style subset includes `GET /v1/models` and
`POST /v1/chat/completions`, Bearer authentication, optional SSE streaming,
and up to 1024 generated tokens. Clients supply their own conversation
history. No tools, function calls or shell execution are available via HTTP.
