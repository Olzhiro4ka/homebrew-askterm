#!/bin/sh
# Build the development CLI in this checkout without changing the Homebrew installation.
set -eu
cd "$(dirname "$0")/.."
dest="$PWD/build"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
fetch_source() {
    name=$1
    url=$(awk -v key="\"$name\"" '$1 == "resource" && $2 == key { getline; gsub(/"/, "", $2); print $2 }' Formula/askterm.rb)
    digest=$(awk -v key="\"$name\"" '$1 == "resource" && $2 == key { getline; getline; gsub(/"/, "", $2); print $2 }' Formula/askterm.rb)
    archive="$tmp/$name.tar.gz"
    curl -q --proto '=https' -fsSL --retry 3 "$url" -o "$archive"
    printf '%s  %s\n' "$digest" "$archive" | shasum -a 256 -c -
    mkdir "$tmp/$name"
    tar -xf "$archive" -C "$tmp/$name" --strip-components 1
}
fetch_source llm-workers
fetch_source llm-text
sh build-engine.sh "$tmp/llm-workers" "$tmp/llm-text" "$dest/libexec"
cp ./*.py LICENSE.llm.asm "$dest/libexec/"
cat > "$dest/askterm" <<'EOF'
#!/bin/sh
exec python3 -EsB "$(dirname "$0")/libexec/askterm.py" "$@"
EOF
chmod +x "$dest/askterm"
if [ "${1:-}" = --test ]; then
    phase=01-qwen3-inference/arm64
    (
        cd "$tmp/llm-workers"
        python3 -B "$phase/test_parity.py" --smoke "$dest/libexec/asm-llm-prefill"
        make -C "$phase" -f Makefile.macos DOTPROD=1 PREFILL=1 THREADS=1 TEXT=1 \
            build/macos/dotprod/threads/prefill/text/test_logits
        python3 -B "$tmp/llm-text/$phase/test_text.py" \
            "$phase/build/macos/dotprod/threads/prefill/text/asm-llm"
        python3 -B scripts/make_synth_hf.py --out "$tmp/hf" --shape q4test
        python3 -B scripts/export_weights.py --model-dir "$tmp/hf" --out "$tmp/test.asmbin" \
            --quant q4_0 --embed-quant q4_0 --q4-search none
        ids=$("$dest/libexec/asm-llm-q4" -m "$tmp/test.asmbin" --tokens 1,2,3,7 -n 5 --print-tokens 2>&1)
        test "$ids" = "GEN_TOKENS:25020,87217,141376,84391,7462"
        python3 -B scripts/export_weights.py --model-dir "$tmp/hf" --out "$tmp/test-q8.asmbin"
        python3 -B "$dest/../scripts/check_native.py" "$tmp/test-q8.asmbin" "$tmp/test.asmbin"
        ASKTERM_MODEL="$tmp/test.asmbin" "$dest/askterm" doctor
    )
fi
