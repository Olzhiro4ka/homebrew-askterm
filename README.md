# AskTerm

A local Git and terminal assistant for Apple Silicon. Ask about your working
tree in English or Russian, preview a command, or chat with a local Qwen3
model. Built-in commands work without weights or network access.

## Install

On an arm64 Mac with Homebrew and Xcode Command Line Tools, run

```sh
brew install olzhiro4ka/askterm/askterm
askterm current
askterm "покажи ветки" --run
```

Update with `brew update && brew upgrade askterm`. Check the installation
with `askterm doctor`. Run `askterm --help` for the installed command list.

**Development build.** The stable 0.1.2 package predates the new Git summary,
plans, file helpers, confirmation modes and model selector. To try the current checkout without
replacing the installed package, run the following in the project root.
The script downloads two pinned source archives and builds the engines.
It does not download model weights. Use Python 3.14 with NumPy for conversion.

```sh
sh scripts/build-local.sh
build/askterm doctor
build/askterm context
```

Use `build/askterm` in place of `askterm` below when testing this checkout.
Rebuild after editing the sources.

## Review a repository

```sh
askterm context
askterm "что у меня изменилось?"
askterm context --json
askterm "покажи текущую ветку"
askterm "show the last 5 commits"
askterm staged
```

`context` reads local Git status immediately. Tracking counts reflect the
last local update of the upstream ref. A partially staged path appears in
both staged and unstaged lists. The JSON object contains `version` (1),
`branch`, `head`, `upstream`, `ahead`, `behind` and arrays named `staged`,
`unstaged`, `conflicts` and `untracked`. Each entry has `status` and `path`,
plus `previous_path` for renames. A detached branch, unborn commit or missing
tracking information uses JSON null. Outside a repository the command exits
with status 1 and returns `version` and `error` in JSON mode.

## Preview and run

```sh
askterm status
askterm new feat/search --preview
askterm switch main
askterm commit "Add search filters"
askterm "new feat/search and commit Add search filters"
askterm "переключись на main и закоммить подготовленные изменения"
askterm --yolo current
```

In a terminal, AskTerm prints the command and waits for **Enter** to run it.
Type `n` or press Ctrl-C to cancel. Use `--preview` to see the command only.
Redirecting input or output also defaults to preview. The older `--run` flag
requires an interactive terminal and restricts execution to built-ins.

**`--yolo` (also `-y` or `--yes`) skips all command confirmations**, even
without a terminal, including both steps of a plan and model-generated
commands. A wrong command can delete data, change Git history or send
data over the network with your permissions. There is no sandbox. Use this
flag only for requests and repositories you trust. Git hooks still run.

For unfamiliar requests, the local model can propose a program or pipeline.
AskTerm checks program availability and syntax, then tries once more if the
command fails validation. These checks cannot verify intent. Review the
printed command before pressing Enter. Programs receive argument arrays
directly. Shell expansion, redirection and command lists are unsupported.
No failed execution is retried automatically.

For a branch change followed by a commit, AskTerm displays the directory,
commands and staged files. Supply a subject in the request or enter one
before execution. With `--yolo`, supply the message in the request.
Each step normally needs its own confirmation. AskTerm checks the
repository, HEAD, target branch and staged changes again before execution.
It never stages files automatically. If the second step fails, the selected
branch stays active. Run `askterm context` before retrying.

## Files and build errors

The development Homebrew formula installs zsh completion without editing
shell profiles. The following commands also work in Bash. Quote patterns
to keep the shell from expanding them.

```bash
askterm find '*.py' in "My Project"
askterm largest 5 in ./src
askterm "какие 5 самых больших файлов в этом репозитории"
askterm "найди пять самых больших файлов здесь"
askterm "count lines in README.md"
askterm tail 20 "Build Logs/output.log"
askterm port 8080
printf '%s\n' 'fatal: not a git repository' | askterm diagnose
```

Search uses the selected directory or the current directory and skips
symbolic links. Use a single pattern without spaces. Counts default to 10
and range from 1 to 1000. Sizes are bytes. Asking for the largest files
"in this repository" ranks working files from the Git root, including
non-ignored new files. It skips deleted files and symbolic links.
`count lines` uses `wc -l` and counts newline characters.
`port` lists TCP listeners. `diagnose` reads up to 16384
characters from stdin, reports truncation and shows the last recognized
error with a suggested check. Log text is never executed.

## Optional local Qwen3

```sh
askterm setup
askterm models list
askterm models install 1.7B-q4
askterm models use 1.7B-q4
askterm models use 0.6B
askterm suggest-commit
git diff | askterm ask "Объясни изменения"
askterm chat
```

`setup` installs Qwen3-0.6B Q8. Choose a size with `models install NAME`
and append `-q4` for the smaller Q4_0 format. Installation reports the
remaining download, converted size and free space before fetching weights.
It checks each SHA-256 digest and converts locally. Rerun after an interrupted
download. `models use` validates the model before updating the default.

| Qwen3 | Download | Q8_0 | Q4_0 |
| --- | ---: | ---: | ---: |
| [0.6B](https://huggingface.co/Qwen/Qwen3-0.6B) | 1.51 GB | 614 MiB | 329 MiB |
| [1.7B](https://huggingface.co/Qwen/Qwen3-1.7B) | 4.07 GB | 1753 MiB | 933 MiB |
| [4B](https://huggingface.co/Qwen/Qwen3-4B) | 8.06 GB | 4086 MiB | 2168 MiB |

Allow space for both the download and converted file. See the upstream
model cards and Apache 2.0 license. Weights and the default selection stay
in `~/Library/Application Support/AskTerm` across upgrades and uninstall.
`ASKTERM_MODEL` takes precedence for a trusted Qwen3 Q8_0 v1/v2 or Q4_0 v4
.asmbin file. Q4_K is unsupported.

After setup, inference runs locally. No prompts or repository contents go
to a model service. `suggest-commit` prints a summary of all staged files
and shares a 4000-byte prompt budget between the summary and text changes.
It identifies binaries, omitted files and truncated excerpts. It never
uses the unstaged part of a file. `ask` accepts up to 16384 piped characters.
Output from `ask`, `chat`, `suggest-commit` and the API is never executed.

Chat keeps up to 8192 tokens in a local in-memory key/value cache.
Use `/clear` to restart at position zero and `/exit` to free the session.
Ctrl-C during generation cancels that turn. Use
`askterm chat --temperature 0.6 --seed 42` for top-40 sampling.
Set a custom instruction with `--system "Answer in Russian"` for chat or ask.
Input includes the Qwen3 template. Generation defaults to 128 tokens.
Change it with `-n 256`. Decoding defaults to greedy.

## Engine and development

Stable 0.1.2 uses [alesha-pro/llm.asm](https://github.com/alesha-pro/llm.asm/tree/db1c05124aa4dfb250560f8518cd8adb46e703fe).
The development build pins the Apple Silicon [workers](https://github.com/alesha-pro/llm.asm/pull/425)
and [text input](https://github.com/alesha-pro/llm.asm/pull/424) archives from the
contributor fork by commit and SHA-256. The local patch combines the macOS
[Q4 and prefill](https://github.com/alesha-pro/llm.asm/pull/416) build options
and [symbol fix](https://github.com/alesha-pro/llm.asm/pull/414) with these sources.
These changes are under upstream review. The engine is MIT licensed by
Alexey Fateev. See LICENSE.llm.asm. This tap is an independent project.

Q8 prefill processes up to four prompt tokens together. Chat uses it for all
turns. One-shot requests and the API use it from 32 input tokens onward.
Set `ASKTERM_PREFILL=0` for single-token processing or `1` to always batch.
See [local measurements](BENCHMARKS.md) for the trade-offs. Set `ASKTERM_THREADS` to 1,
2 (default) or 4 to control Q8 projections. Q4 uses its own single-threaded engine.
An explicit `ASKTERM_ENGINE` selects a compatible token executable for
one-shot requests and the API. Chat loads its matching library beside the
Python modules. Short chat messages use native BPE. The Python encoder
handles longer messages and embedded NULs.

```sh
python3 -B -m unittest discover -s tests
sh scripts/build-local.sh --test
python3 -B scripts/check_commands.py
python3 -B scripts/benchmark.py build/libexec "$HOME/Library/Application Support/AskTerm/Qwen3-0.6B.asmbin"
```

`check_commands.py` needs the development build and local weights. It compares
previews against the expected arguments for 11 calibration requests without
executing any generated commands. The reference model is Qwen3-0.6B Q8.

## Local API

`askterm serve` listens only at `http://127.0.0.1:8765/v1`. Copy the
generated session key into your client as its API key, or set
`ASKTERM_API_KEY` to a private random value of at least 16 characters.
Use model name `askterm`, temperature 0 and text messages. The server
accepts one request at a time. Stop with Ctrl-C.

The supported OpenAI-style subset includes `GET /v1/models` and
`POST /v1/chat/completions`, Bearer authentication, optional SSE streaming
and up to 1024 generated tokens. Clients supply their own conversation
history. Disconnect to cancel a request. Keep the write side of the
connection open until the response arrives. No tools, function calls or
shell execution are available via HTTP.

In VS Code with REST Client, set the same `ASKTERM_API_KEY` in the
environments of the editor and server. Save this as a local `.http`
file and choose **Send Request**. Keep the key out of the file.

```http
POST http://127.0.0.1:8765/v1/chat/completions
Authorization: Bearer {{$processEnv ASKTERM_API_KEY}}
Content-Type: application/json

{"model":"askterm","temperature":0,"messages":[{"role":"user","content":"Explain git status -sb"}]}
```
