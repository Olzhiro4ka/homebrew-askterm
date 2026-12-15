#!/bin/sh
# Arguments: #425 archive, #424 archive and output directory.
set -eu
src=$(cd "$(dirname "$0")" && pwd)
phase=01-qwen3-inference/arm64
patch -d "$1" -p1 -F0 < "$src/patches/macos.patch"
cp "$2/$phase/main.S" "$2/$phase/text.S" "$1/$phase/"
mkdir -p "$3"
build_variant() {
    variant=$1
    suffix=$2
    shift 2
    make -C "$engine" -f Makefile.macos DOTPROD=1 TEXT=1 "$@"
    out="$engine/build/macos/dotprod/$variant/text"
    sh "$src/build-session.sh" "$engine" "$out" "$suffix"
    cp "$out/asm-llm" "$dest/asm-llm$suffix"
    cp "$out/libaskterm$suffix.dylib" "$dest/libaskterm$suffix.dylib"
}
engine="$1/$phase"
dest=$3
build_variant threads "" THREADS=1
build_variant threads/prefill -prefill THREADS=1 PREFILL=1
build_variant q4 -q4 Q4=1
cp "$1/scripts/export_weights.py" "$1/scripts/atomic_output.py" "$dest/"
echo 'e86dcc8+79c1ca4+0ea94c3+4792ea0' > "$dest/engine-version"
