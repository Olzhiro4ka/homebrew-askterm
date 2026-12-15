#!/bin/sh
# Link only objects from the corresponding executable's build.
set -eu
phase=$1
out=$2
suffix=$3
set -- "$out/text.o" "$out/syscalls.o" "$out/transformer.o" "$out/attention.o" "$out/math.o" "$out/matmul.o"
case "$suffix" in
    -q4) set -- "$@" "$out/q4.o"; flags=-Wa,-defsym,Q4=1 ;;
    -prefill) set -- "$@" "$out/darwin_workers.o" "$out/prefill.o"; flags=-Wa,-defsym,PREFILL=1 ;;
    "") set -- "$@" "$out/darwin_workers.o"; flags=-Wa,-defsym,THREADS=1 ;;
    *) exit 2 ;;
esac
xcrun clang -arch arm64 -Wa,-defsym,DARWIN=1 "$flags" -I"$phase" -x assembler -c \
    -o "$out/bridge.o" "$(dirname "$0")/bridge.S"
xcrun clang -dynamiclib -arch arm64 -nostdlib -Wl,-headerpad_max_install_names \
    -Wl,-install_name,@rpath/libaskterm"$suffix".dylib \
    -o "$out/libaskterm$suffix.dylib" "$out/bridge.o" "$@" -lSystem
