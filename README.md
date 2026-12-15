# asmsh

A local terminal assistant for Apple Silicon. Preview Git commands in English
or Russian, draft commit messages from staged changes, and ask questions
about piped text. Common commands work immediately, even offline.

## Install

On an arm64 Mac with Homebrew and Xcode Command Line Tools, run

```sh
brew tap Olzhiro4ka/asmsh
brew install asmsh
asmsh current
asmsh "покажи ветки" --run
```

Update with `brew update && brew upgrade asmsh`. Check paths with
`asmsh doctor`. Run `asmsh --help` to see the built-ins.

## Git and shell

```sh
asmsh status
asmsh new feat/search --run
asmsh switch main --run
asmsh staged --run
asmsh commit "Add search filters" --run
asmsh "покажи текущую ветку"
asmsh "свободное место" --run
```

Each command is a preview until you add `--run` and confirm at an
interactive terminal. Only built-ins can run. They pass arguments directly
to system programs. Git commits include only files you staged yourself.
Use trusted repositories. Normal Git configuration, pagers and hooks apply.

## Optional local Qwen3

```sh
asmsh setup
asmsh "list the 10 largest files in the current folder"
asmsh suggest-commit
git diff | asmsh ask "Объясни изменения"
asmsh chat
```

Setup downloads [Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B)
from Hugging Face, checks each SHA-256 digest and converts the weights
locally. Allow about 2.5 GB during conversion. The resulting Q8_0 file is
about 614 MiB. Rerun setup after an interrupted download. See the upstream
model card and Apache 2.0 license. Model weights stay outside Homebrew in
`~/Library/Application Support/asmsh` across upgrades and uninstall.
Set `ASMSH_MODEL` to use your own trusted Qwen3 Q8_0 v1/v2 .asmbin file.

After setup, inference runs locally. No prompts or repository contents go
to a model service. The assistant reads a diff only for `suggest-commit`
(first 4000 staged bytes) or when you pipe it into `ask` (up to 16384
characters). Treat generated commands as untrusted text. Always inspect
them before pasting. A small model can misunderstand a request. Generated
commands are preview-only, even with `--run`.

Chat keeps the transcript in memory and recomputes context each turn.
Use `/clear` to reset and `/exit` to leave. Input is limited to 8192
tokens including the Qwen3 template. Generation defaults to 128 tokens.
Change it with `-n 256`. Decoding is greedy. The built-in BPE encoder
uses whole-message merges like the default llm.asm CPU encoder.

## Engine and development

Homebrew builds the native DotProd executable and installs the exporter
from [alesha-pro/llm.asm](https://github.com/alesha-pro/llm.asm/tree/db1c05124aa4dfb250560f8518cd8adb46e703fe).
The formula pins the source archive by SHA-256. The engine is MIT licensed
by Alexey Fateev. See LICENSE.llm.asm. This tap is an independent project.
The launcher uses Python 3.14. NumPy is needed for model conversion.

```sh
python3 -B -m unittest discover -s tests
ASMSH_ENGINE=/path/to/asm-llm ASMSH_MODEL=/path/to/model.asmbin python3 asmsh.py ask "Hello"
```
