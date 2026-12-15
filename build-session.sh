#!/bin/sh
# Build the interactive session library from the same pinned objects as the CLI.
set -eu
phase=$1
out=$phase/build/macos/dotprod
xcrun clang -arch arm64 -Wa,-defsym,DARWIN=1 -I"$phase" -x assembler -c -o "$out/bridge.o" bridge.S
# Homebrew rewrites the library ID to a longer path when creating a bottle.
xcrun clang -dynamiclib -arch arm64 -nostdlib -Wl,-headerpad_max_install_names \
    -Wl,-install_name,@rpath/libaskterm.dylib \
    -o "$out/libaskterm.dylib" "$out/bridge.o" "$out/syscalls.o" "$out/transformer.o" \
    "$out/attention.o" "$out/math.o" "$out/matmul.o" -lSystem
