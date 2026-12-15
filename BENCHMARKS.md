# Local engine measurements

Apple M4, 16 GiB unified memory, macOS 26.6.2 arm64, Apple clang 17,
Python 3.14.7. Measured on 15 December 2026. Baseline is the installed
AskTerm 0.1.2 DotProd executable at llm.asm `db1c051`. The development build
uses `e86dcc8`, `79c1ca4`, `0ea94c3` and `4792ea0`. Model revisions and
file digests are in `setup_model.py`.

Every launch starts a new process. Timing starts just before process launch
with the input IDs already encoded. The first launch is reported separately.
Subsequent figures are medians of five launches. The OS file cache was
not flushed. These numbers include normal desktop load and memory pressure.
Some of the earlier runs overlapped weight conversion. Do not extrapolate
them to an idle machine or to sustained chat generation.

## Reproduce

Run `sh scripts/build-local.sh` first. Use `build/askterm models install NAME`
for each model of interest. The benchmark never downloads weights. It checks
that greedy token IDs agree across repeated launches and Q8 configurations.

```sh
data="$HOME/Library/Application Support/AskTerm"
baseline="$(brew --prefix askterm)/libexec/asm-llm"
python3 -B scripts/benchmark.py build/libexec "$data/Qwen3-0.6B.asmbin" --baseline "$baseline"
python3 -B scripts/benchmark.py build/libexec "$data/Qwen3-0.6B.asmbin" --baseline "$baseline" --selected --long
for name in 0.6B 0.6B-q4 1.7B 1.7B-q4 4B 4B-q4; do
  python3 -B scripts/benchmark.py build/libexec "$data/Qwen3-$name.asmbin" --selected --compact
done
```

## Q8 thread count and prompt processing

The short input asked for the current Git branch, using the user-only
Qwen3 template. Each Q8 configuration produced identical tokens to the
other configurations of the same model. The tables report milliseconds.
The 0.6B numbers use the second run, after conversion finished. For 1.7B,
run the first command with the 1.7B model and omit `--baseline`.

| Model | Prompt processing | Threads | First launch total | Repeat first token | Repeat total |
| --- | --- | ---: | ---: | ---: | ---: |
| 0.6B | 0.1.2 | 1 | 2047 | 609 | 662 |
| 0.6B | Single | 1 | 2267 | 1462 | 1603 |
| 0.6B | Single | 2 | 1158 | 556 | 623 |
| 0.6B | Single | 4 | 836 | 1060 | 1143 |
| 0.6B | Batch | 1 | 870 | 625 | 713 |
| 0.6B | Batch | 2 | 879 | 844 | 954 |
| 0.6B | Batch | 4 | 1626 | 880 | 954 |
| 1.7B | Single | 1 | 13297 | 4386 | 5273 |
| 1.7B | Single | 2 | 4019 | 3322 | 3954 |
| 1.7B | Single | 4 | 2787 | 2517 | 2935 |
| 1.7B | Batch | 1 | 2981 | 3706 | 4856 |
| 1.7B | Batch | 2 | 3425 | 3095 | 3592 |
| 1.7B | Batch | 4 | 3411 | 2646 | 3085 |

With the longer 67-token input, the 0.6B baseline delivered the first token
in 1283 ms and finished in 1336 ms. Batched prefill with two threads took
1225 ms and 1263 ms respectively. Both returned the same tokens. The short
input favored two threads without batching. The development build uses a
32-token threshold for one-shot requests as a heuristic. There is no
measured exact crossover point. Interactive chat keeps the same batched
library across turns.

## Fixed-size engine test

The compact test supplies two raw tokens (`git branch`) and requests three
more. This keeps input and output lengths identical across models. Q8 uses
batched prefill with two threads. Q4 uses single-token processing with one
thread. First-token latency (TTFT) and total time are in milliseconds.
Decode speed measures the two intervals between output tokens. RSS is
the child process peak resident memory in MiB, which can be below file
size when the OS evicts mapped pages.

| Model | First launch total | Repeat TTFT | Repeat total | Tokens/s | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0.6B Q8 | 451.5 | 95.0 | 124.7 | 77.4 | 607.8 |
| 0.6B Q4 | 157.6 | 76.9 | 130.4 | 38.8 | 323.4 |
| 1.7B Q8 | 4824.3 | 598.6 | 925.4 | 6.5 | 1747.4 |
| 1.7B Q4 | 2337.4 | 209.5 | 360.6 | 13.8 | 926.9 |
| 4B Q8 | 28567.2 | 8451.9 | 25752.6 | 0.1 | 3677.3 |
| 4B Q4 | 6138.0 | 1184.9 | 1589.6 | 5.2 | 2162.2 |

## Command quality

The short English question was `Git command to show the current branch.
Command only.` In user-only chat mode the 0.6B and 1.7B models and 4B Q4
suggested `git branch`, which lists branches. 4B Q8 returned
`git branch --show-current` but one repeated launch timed out before the
first token at 90 seconds. There is no complete five-repeat chat median
for that configuration.

On the Russian question asking for five recent commits, 1.7B Q4 invented
a Git option. The other completed runs started an explanation instead of
a command within the 12-token budget. These two examples measure a narrow
failure mode. They do not establish an overall model ranking. AskTerm
recognizes both requests offline and previews the exact built-ins
`git branch --show-current` and `git log --oneline -5`.

## CLI command checks

On the local Qwen3-0.6B Q8 build, the initial instruction produced one
correct command for the first five requests in `scripts/check_commands.py`.
Adding three fixed examples improved that to four, but led to unrelated
port lookups for Python version and username requests in a second set.
The CLI now selects at most one example by topic. TCP listeners, extension
search and line counts use offline argument builders.

Run the check after building the CLI with the default 0.6B Q8 weights.

```sh
ASKTERM_MODEL="$HOME/Library/Application Support/AskTerm/Qwen3-0.6B.asmbin" python3 -B scripts/check_commands.py
```

The final run matched all 11 expected argument lists, four from built-ins
and seven from generation. These requests guided implementation. The result
measures regression coverage on these examples only. It gives no accuracy
estimate for new requests. The check never runs the generated commands.
