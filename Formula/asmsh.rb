class Asmsh < Formula
  desc "Local Git and terminal assistant for Apple Silicon powered by llm.asm"
  homepage "https://github.com/Olzhiro4ka/homebrew-asmsh"
  url "https://github.com/Olzhiro4ka/homebrew-asmsh.git",
      tag:      "v0.1.0",
      revision: "7f7f7607b305e3dedcde76812dc57438653ceabd"
  license "MIT"
  head "https://github.com/Olzhiro4ka/homebrew-asmsh.git", branch: "main"

  bottle do
    root_url "https://github.com/Olzhiro4ka/homebrew-asmsh/releases/download/v0.1.0"
    sha256 cellar: :any, arm64_tahoe:   "89f5eca5d008fd103d438d7884dbe3642bb7fc2bc3600397a73c7f40e54df84a"
    sha256 cellar: :any, arm64_sequoia: "aad48154124fd7e3ef1349dfce43949b2b14b8c5d83d20b91791031f8d1868bd"
  end

  depends_on :macos
  depends_on arch: :arm64
  depends_on "numpy"
  depends_on "python@3.14"

  resource "llm.asm" do
    url "https://codeload.github.com/alesha-pro/llm.asm/tar.gz/db1c05124aa4dfb250560f8518cd8adb46e703fe"
    sha256 "5b7724f609a36c6541ab469eeefb661dda73383c14d65e94466aaef47bde038b"
  end

  def install
    libexec.install "asmsh.py", "engine.py", "setup_model.py", "session.py", "api.py", "LICENSE.llm.asm"
    source = buildpath
    resource("llm.asm").stage do
      phase = "01-qwen3-inference/arm64"
      system "make", "-C", phase, "-f", "Makefile.macos", "DOTPROD=1"
      cp source/"bridge.S", "."
      system "sh", source/"build-session.sh", phase
      libexec.install "#{phase}/build/macos/dotprod/asm-llm"
      libexec.install "#{phase}/build/macos/dotprod/libasmsh.dylib"
      libexec.install "scripts/export_weights.py", "scripts/atomic_output.py"
    end
    python = Formula["python@3.14"].opt_bin/"python3.14"
    (bin/"asmsh").write <<~SH
      #!/bin/sh
      exec "#{python}" -EsB "#{libexec}/asmsh.py" "$@"
    SH
  end

  test do
    assert_equal "$ git status --short --branch", shell_output("#{bin}/asmsh status").strip
    assert_match "Engine ok", shell_output("#{bin}/asmsh doctor")
    assert_predicate libexec/"libasmsh.dylib", :exist?
    assert_match "usage:", shell_output("#{libexec}/asm-llm 2>&1", 2)
  end
end
